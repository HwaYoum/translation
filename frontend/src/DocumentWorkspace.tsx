import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CircleAlert,
  Download,
  FileSearch,
  Languages,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Save
} from "lucide-react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";

import { api, downloadFromApi } from "./api";
import { jobStatusKey } from "./gpuStatus";
import { useLanguage } from "./i18n";
import {
  canCompleteTranslationReview,
  canRetryExtraction,
  downloadItems,
  documentStatusFromTranslations,
  firstTranslationBlockOnPage,
  hasRetryableTranslationBlocks,
  isGemma4ReviewBlock,
  isResolvedTranslationFailureJob,
  latestTranslationTabs,
  relativePageOffset,
  replaceProcessingJob,
  shouldPollWorkspace,
  targetLanguageOptions,
  translationTabMode,
  translationDraftForEdit,
  translationPages,
  translationSourceOptions
} from "./translationWorkspace";
import type {
  DocumentRecord,
  LanguageCode,
  OcrBlock,
  OcrDocument,
  ProcessingMode,
  ProcessingJob,
  TranslationDocument
} from "./types";

type WorkspaceMode = "extraction" | "translation" | `translation:${string}`;
type TranslationSourceMode = "pdf" | "extraction";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url
).toString();

const languageLabels: Record<LanguageCode, string> = {
  sv: "스웨덴어",
  en: "영어",
  ko: "한국어"
};

const languageTabLabels: Record<LanguageCode, string> = {
  sv: "Swedish",
  en: "English",
  ko: "Korean"
};

function fallbackTarget(source: LanguageCode): LanguageCode {
  return source === "en" ? "sv" : "en";
}

export function normalizePageNumber(value: string, pageCount: number): number | null {
  const page = Number(value);
  if (!Number.isInteger(page) || pageCount < 1) return null;
  return Math.min(Math.max(page, 1), pageCount);
}

export function clampZoom(percent: number): number {
  return Math.min(Math.max(percent, 50), 200);
}

export function pageAtViewportMidpoint(
  container: HTMLElement,
  pages: Map<number, HTMLElement>
): number | null {
  const viewport = container.getBoundingClientRect();
  const midpoint = (viewport.top + viewport.bottom) / 2;
  let bestPage: number | null = null;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (const [pageIndex, page] of pages) {
    const bounds = page.getBoundingClientRect();
    if (bounds.top <= midpoint && midpoint <= bounds.bottom) return pageIndex;
    const distance = Math.min(
      Math.abs(bounds.top - midpoint),
      Math.abs(bounds.bottom - midpoint)
    );
    if (distance < bestDistance) {
      bestPage = pageIndex;
      bestDistance = distance;
    }
  }
  return bestPage;
}

export function scrollPdfPage(container: HTMLElement, page: HTMLElement) {
  container.scrollTo({
    top:
      container.scrollTop +
      page.getBoundingClientRect().top -
      container.getBoundingClientRect().top,
    behavior: "smooth"
  });
}

export function scrollElementCentered(container: HTMLElement, element: HTMLElement) {
  const bounds = element.getBoundingClientRect();
  container.scrollTo({
    top: Math.max(
      0,
      container.scrollTop +
      bounds.top -
      container.getBoundingClientRect().top -
      (container.clientHeight - bounds.height) / 2
    ),
    behavior: "smooth"
  });
}

export function runPairedScroll(
  container: HTMLElement,
  lock: { current: boolean },
  scroll: () => void
) {
  lock.current = true;
  let timeoutId: number | null = null;
  const release = () => {
    container.removeEventListener("scrollend", release);
    if (timeoutId !== null) globalThis.clearTimeout(timeoutId);
    lock.current = false;
  };
  container.addEventListener("scrollend", release, { once: true });
  timeoutId = globalThis.setTimeout(release, 1000);
  scroll();
}

export function canCompleteExtractionReview(
  blockCount: number,
  reviewComplete: boolean,
  hasUnsavedSource: boolean,
  busy: string | null
) {
  return blockCount > 0 && !reviewComplete && !hasUnsavedSource && busy === null;
}

export function extractionReviewIsComplete(
  persistedReviewComplete: boolean | undefined
) {
  return persistedReviewComplete === true;
}

export function sourceIsReadyForTranslation(
  processingMode: ProcessingMode,
  revision: number | undefined,
  reviewComplete: boolean
) {
  return reviewComplete || (processingMode === "automatic" && revision === 1);
}

export function isBlockHighlighted(
  blockId: string,
  selectedBlockId: string | null,
  hoveredBlockId: string | null
) {
  return selectedBlockId === blockId || hoveredBlockId === blockId;
}

export function recordBlockSelection(
  event: { currentTarget: { selectionStart: number } },
  blockId: string,
  dispatch: (
    update: (items: Record<string, number>) => Record<string, number>
  ) => void
) {
  const selectionStart = event.currentTarget.selectionStart;
  dispatch((items) => ({ ...items, [blockId]: selectionStart }));
}

export function compareBlocksByPdfPosition(a: OcrBlock, b: OcrBlock): number {
  const aSegment = a.segments[0];
  const bSegment = b.segments[0];
  const pageDifference =
    (aSegment?.pageIndex ?? Number.MAX_SAFE_INTEGER) -
    (bSegment?.pageIndex ?? Number.MAX_SAFE_INTEGER);
  if (pageDifference) return pageDifference;
  const topDifference =
    (aSegment?.bbox[1] ?? Number.MAX_SAFE_INTEGER) -
    (bSegment?.bbox[1] ?? Number.MAX_SAFE_INTEGER);
  const leftDifference =
    (aSegment?.bbox[0] ?? Number.MAX_SAFE_INTEGER) -
    (bSegment?.bbox[0] ?? Number.MAX_SAFE_INTEGER);
  if (Math.abs(topDifference) <= 12 && leftDifference) return leftDifference;
  return topDifference || leftDifference;
}

function decodeTableText(value: string): string {
  const namedEntities: Record<string, string> = {
    amp: "&",
    apos: "'",
    gt: ">",
    lt: "<",
    nbsp: " ",
    quot: '"'
  };
  return value
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]+>/g, "")
    .replace(/&#(x[0-9a-f]+|\d+);/gi, (_, code: string) => {
      const point = Number.parseInt(code.startsWith("x") ? code.slice(1) : code, code.startsWith("x") ? 16 : 10);
      return Number.isSafeInteger(point) && point >= 0 && point <= 0x10ffff
        ? String.fromCodePoint(point)
        : "";
    })
    .replace(/&(amp|apos|gt|lt|nbsp|quot);/gi, (_, name: string) => namedEntities[name.toLowerCase()])
    .trim();
}

function parseMineruTable(text: string) {
  const tableMatch = text.match(/<table\b[^>]*>[\s\S]*?<\/table>/i);
  if (tableMatch) {
    const rows: string[][] = [];
    for (const rowMatch of tableMatch[0].matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/gi)) {
      const cells = [...rowMatch[1].matchAll(/<t[dh]\b[^>]*>([\s\S]*?)<\/t[dh]>/gi)]
        .map((cell) => decodeTableText(cell[1]));
      if (cells.length) rows.push(cells);
    }
    if (!rows.length) return null;
    const start = tableMatch.index ?? 0;
    return {
      caption: decodeTableText(text.slice(0, start)),
      footnote: decodeTableText(text.slice(start + tableMatch[0].length)),
      rows
    };
  }

  const lines = text.split(/\r?\n/);
  const separatorIndex = lines.findIndex((line) =>
    /^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$/.test(line)
  );
  if (separatorIndex < 1) return null;
  const rowIndexes = [separatorIndex - 1];
  for (let index = separatorIndex + 1; index < lines.length; index += 1) {
    if (!/^\s*\|.*\|\s*$/.test(lines[index])) break;
    rowIndexes.push(index);
  }
  const rows = rowIndexes.map((index) => lines[index]
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((cell) => cell.trim()));
  return {
    caption: lines.slice(0, separatorIndex - 1).join("\n").trim(),
    footnote: lines.slice(rowIndexes[rowIndexes.length - 1] + 1).join("\n").trim(),
    rows
  };
}

export function SourceBlockPreview({ block }: { block: OcrBlock }) {
  const level = Math.min(Math.max(block.level ?? 1, 1), 4);
  const table = block.type === "table" ? parseMineruTable(block.text) : null;

  return (
    <div
      className="source-block-preview"
      data-block-type={block.type}
      data-role={block.role}
    >
      {table ? (
        <figure className="source-table">
          {table.caption && <figcaption>{table.caption}</figcaption>}
          <div className="source-table-scroll">
            <table>
              <tbody>
                {table.rows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {row.map((cell, cellIndex) => <td key={cellIndex}>{cell}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {table.footnote && <p className="source-table-footnote">{table.footnote}</p>}
        </figure>
      ) : block.type === "title" ? (
        <div className="source-heading" role="heading" aria-level={level}>
          {block.text}
        </div>
      ) : block.type === "equation" || block.type === "table" ? (
        <pre>{block.text}</pre>
      ) : (
        <p>{block.text}</p>
      )}
    </div>
  );
}

export function DocumentWorkspace({
  document,
  onStatusChange
}: {
  document: DocumentRecord;
  onStatusChange?: (status: string) => void;
}) {
  const { language, t } = useLanguage();
  const [mode, setMode] = useState<WorkspaceMode>("extraction");
  const [translationSourceMode, setTranslationSourceMode] = useState<TranslationSourceMode>("pdf");
  const [translationScrollSync, setTranslationScrollSync] = useState(true);
  const [extraction, setExtraction] = useState<OcrDocument | null>(null);
  const [translations, setTranslations] = useState<TranslationDocument[]>([]);
  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [translationSourceKey, setTranslationSourceKey] = useState("extraction");
  const [targetLanguage, setTargetLanguage] = useState<LanguageCode>(
    document.target_language ?? fallbackTarget(document.source_language)
  );
  const [sourceDrafts, setSourceDrafts] = useState<Record<string, string>>({});
  const [sourceTypeDrafts, setSourceTypeDrafts] = useState<Record<string, string>>({});
  const [sourceRoleDrafts, setSourceRoleDrafts] = useState<Record<string, "content" | "discarded">>({});
  const [translationDrafts, setTranslationDrafts] = useState<Record<string, string>>({});
  const [splitOffsets, setSplitOffsets] = useState<Record<string, number>>({});
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [downloadMenuOpen, setDownloadMenuOpen] = useState(false);
  const [selectedDownloadKeys, setSelectedDownloadKeys] = useState<string[]>([]);
  const [includeHeadersFooters, setIncludeHeadersFooters] = useState(false);
  const [reviewPromptCount, setReviewPromptCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [pdfPageCount, setPdfPageCount] = useState(0);
  const [currentPage, setCurrentPage] = useState(0);
  const [pageInput, setPageInput] = useState("1");
  const [zoomPercent, setZoomPercent] = useState(100);
  const [selectedBlockId, setSelectedBlockId] = useState<string | null>(null);
  const [hoveredBlockId, setHoveredBlockId] = useState<string | null>(null);
  const [editingBlockId, setEditingBlockId] = useState<string | null>(null);
  const [editingTranslationBlockId, setEditingTranslationBlockId] = useState<string | null>(null);
  const pdfScrollRef = useRef<HTMLDivElement>(null);
  const resultScrollRef = useRef<HTMLDivElement>(null);
  const translationSourceScrollRef = useRef<HTMLDivElement>(null);
  const translationResultScrollRef = useRef<HTMLDivElement>(null);
  const reviewCompleteButtonRef = useRef<HTMLButtonElement>(null);
  const pdfPageRefs = useRef(new Map<number, HTMLDivElement>());
  const translationSourcePageRefs = useRef(new Map<number, HTMLElement>());
  const translationResultPageRefs = useRef(new Map<number, HTMLElement>());
  const pdfScrollFrameRef = useRef<number | null>(null);
  const translationScrollFrameRef = useRef<number | null>(null);
  const synchronizedScrollRef = useRef(false);
  const translationScrollSyncRef = useRef(true);
  const documentIdRef = useRef(document.id);
  const onStatusChangeRef = useRef(onStatusChange);
  const reportedStatusRef = useRef(document.status);
  documentIdRef.current = document.id;
  onStatusChangeRef.current = onStatusChange;
  reportedStatusRef.current = document.status;

  const refresh = useCallback(async () => {
    setError("");
    try {
      const [nextExtraction, nextTranslations, nextJobs] = await Promise.all([
        api.getExtraction(document.id),
        api.listTranslations(document.id),
        api.listDocumentJobs(document.id)
      ]);
      if (documentIdRef.current !== document.id) return;
      setExtraction(nextExtraction);
      setTranslations(nextTranslations);
      setJobs(nextJobs);
      const nextDocumentStatus = documentStatusFromTranslations(nextTranslations);
      if (nextDocumentStatus && nextDocumentStatus !== reportedStatusRef.current) {
        reportedStatusRef.current = nextDocumentStatus;
        onStatusChangeRef.current?.(nextDocumentStatus);
      }
    } catch (caught) {
      if (documentIdRef.current !== document.id) return;
      setError(caught instanceof Error ? t(caught.message) : t("문서 상태를 불러오지 못했습니다."));
    } finally {
      if (documentIdRef.current === document.id) setLoading(false);
    }
  }, [document.id, t]);

  useEffect(() => {
    setLoading(true);
    setExtraction(null);
    setTranslations([]);
    setJobs([]);
    setSourceDrafts({});
    setSourceTypeDrafts({});
    setSourceRoleDrafts({});
    setTranslationDrafts({});
    setPdfPageCount(0);
    setCurrentPage(0);
    setPageInput("1");
    setZoomPercent(100);
    setSelectedBlockId(null);
    setHoveredBlockId(null);
    setEditingBlockId(null);
    setEditingTranslationBlockId(null);
    setDownloadMenuOpen(false);
    setSelectedDownloadKeys([]);
    setIncludeHeadersFooters(false);
    setReviewPromptCount(0);
    pdfPageRefs.current.clear();
    translationSourcePageRefs.current.clear();
    translationResultPageRefs.current.clear();
    setMode("extraction");
    setTranslationSourceMode("pdf");
    setTranslationSourceKey("extraction");
    setTargetLanguage(document.target_language ?? fallbackTarget(document.source_language));
    void refresh();
  }, [document.source_language, document.target_language, refresh]);

  useEffect(() => {
    setPageInput(String(currentPage + 1));
  }, [currentPage]);

  useEffect(() => {
    const frame = requestAnimationFrame(() => scrollToPdfPage(currentPage));
    return () => cancelAnimationFrame(frame);
  }, [zoomPercent]);

  useEffect(() => () => {
    if (pdfScrollFrameRef.current !== null) {
      cancelAnimationFrame(pdfScrollFrameRef.current);
    }
    if (translationScrollFrameRef.current !== null) {
      cancelAnimationFrame(translationScrollFrameRef.current);
    }
  }, []);

  useEffect(() => {
    if (!reviewPromptCount) return;
    const button = reviewCompleteButtonRef.current;
    if (!button) return;
    button.focus({ preventScroll: true });
    const reduceMotion = globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches;
    button.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "nearest" });
    if (!reduceMotion) {
      button.animate(
        [
          { transform: "translateX(0)" },
          { transform: "translateX(-5px)" },
          { transform: "translateX(5px)" },
          { transform: "translateX(0)" }
        ],
        { duration: 360, easing: "ease-out" }
      );
    }
  }, [reviewPromptCount]);

  const polling = shouldPollWorkspace(jobs, translations);
  useEffect(() => {
    if (!polling) return;
    const timer = globalThis.setInterval(() => void refresh(), 2000);
    return () => globalThis.clearInterval(timer);
  }, [polling, refresh]);

  const allBlocks = useMemo(
    () => extraction?.pages.flatMap((page) => page.blocks) ?? [],
    [extraction]
  );
  const sourceBlocks = useMemo(
    () => allBlocks
      .filter((block) => block.text.trim())
      .sort(compareBlocksByPdfPosition),
    [allBlocks]
  );
  const mergeableBlocks = useMemo(
    () => sourceBlocks.filter((block) => block.role === "content" && block.editable),
    [sourceBlocks]
  );
  const sourceBlocksById = useMemo(
    () => new Map(sourceBlocks.map((block) => [block.blockId, block])),
    [sourceBlocks]
  );
  const sourceBlockOrder = useMemo(
    () => new Map(sourceBlocks.map((block, index) => [block.blockId, index])),
    [sourceBlocks]
  );
  const filteredBlocks = useMemo(() => {
    const normalized = query.trim().toLocaleLowerCase();
    if (!normalized) return sourceBlocks;
    return sourceBlocks.filter((block) => block.text.toLocaleLowerCase().includes(normalized));
  }, [query, sourceBlocks]);
  const translationTabs = useMemo(
    () => latestTranslationTabs(translations),
    [translations]
  );
  const translationId = mode.startsWith("translation:")
    ? mode.slice("translation:".length)
    : null;
  const translation = translationTabs.find((item) => item.id === translationId) ?? null;
  const groupedTranslationPages = useMemo(
    () => translationPages(translation?.blocks ?? [], sourceBlockOrder),
    [sourceBlockOrder, translation]
  );
  const translationSources = useMemo(
    () => translationSourceOptions(document.source_language, translations, language),
    [document.source_language, language, translations]
  );
  const selectedTranslationSource = translationSources.find(
    (item) => item.key === translationSourceKey
  ) ?? translationSources[0];
  const effectiveSourceLanguage = selectedTranslationSource.language;
  const existingTargetTranslation = translationTabs.find(
    (item) => item.targetLanguage === targetLanguage &&
      item.sourceLanguage === effectiveSourceLanguage &&
      (item.sourceTranslationId ?? null) === selectedTranslationSource.translationId
  );
  const currentJob = [...jobs].reverse().find((job) =>
    (job.status === "queued" || job.status === "running" || job.status === "failed") &&
    (!translation || !job.translation_id || job.translation_id === translation.id) &&
    !isResolvedTranslationFailureJob(job, translations)
  );
  const reviewComplete = extractionReviewIsComplete(extraction?.reviewComplete);
  const sourceReady = sourceIsReadyForTranslation(
    document.processing_mode,
    extraction?.revision,
    reviewComplete
  );
  const availableDownloads = useMemo(
    () => downloadItems(
      document,
      reviewComplete,
      translations,
      language,
      includeHeadersFooters,
      sourceBlocks.length > 0
    ),
    [
      document,
      includeHeadersFooters,
      language,
      reviewComplete,
      sourceBlocks.length,
      translations
    ]
  );
  const hasUnsavedSource = sourceBlocks.some(
    (block) => (
      (sourceDrafts[block.blockId] !== undefined && sourceDrafts[block.blockId] !== block.text) ||
      (sourceTypeDrafts[block.blockId] !== undefined && sourceTypeDrafts[block.blockId] !== block.type) ||
      (sourceRoleDrafts[block.blockId] !== undefined && sourceRoleDrafts[block.blockId] !== block.role)
    )
  );

  function selectBlock(blockId: string, pageIndex: number, side: "pdf" | "text") {
    setSelectedBlockId(blockId);
    setCurrentPage(pageIndex);
    if (side === "pdf") {
      const container = resultScrollRef.current;
      const block = globalThis.document.getElementById(`source-${blockId}`);
      if (container && block) centerPairedElement(container, block);
    } else {
      scrollToPdfBlock(blockId, pageIndex);
    }
  }

  function selectTranslationBlock(
    blockId: string,
    pageIndex: number,
    side: "source" | "translation"
  ) {
    setSelectedBlockId(blockId);
    setCurrentPage(pageIndex);
    if (side === "source") {
      const paired = globalThis.document.getElementById(`translation-result-${blockId}`);
      if (translationResultScrollRef.current && paired) {
        centerPairedElement(translationResultScrollRef.current, paired);
      }
    } else if (translationSourceMode === "pdf") {
      scrollToPdfBlock(blockId, pageIndex);
    } else {
      const paired = globalThis.document.getElementById(`translation-source-${blockId}`);
      if (translationSourceScrollRef.current && paired) {
        centerPairedElement(translationSourceScrollRef.current, paired);
      }
    }
  }

  function centerPairedElement(container: HTMLElement, element: HTMLElement) {
    runPairedScroll(container, synchronizedScrollRef, () => {
      scrollElementCentered(container, element);
    });
  }

  function scrollToSourceBlock(blockId: string) {
    const container = resultScrollRef.current;
    const block = globalThis.document.getElementById(`source-${blockId}`);
    if (container && block) scrollElementCentered(container, block);
  }

  function scrollToPdfBlock(blockId: string, pageIndex: number) {
    const container = pdfScrollRef.current;
    if (!container) return;
    const block = globalThis.document.getElementById(`pdf-block-${blockId}-${pageIndex}-0`);
    if (block) centerPairedElement(container, block);
    else {
      const page = pdfPageRefs.current.get(pageIndex);
      if (page) runPairedScroll(container, synchronizedScrollRef, () => {
        scrollPdfPage(container, page);
      });
    }
  }

  function scrollExtractionToPage(pageIndex: number) {
    if (mode !== "extraction") return;
    const block = filteredBlocks.find((item) =>
      item.segments.some((segment) => segment.pageIndex === pageIndex)
    );
    if (block) scrollToSourceBlock(block.blockId);
  }

  function scrollTranslationToPage(pageIndex: number) {
    if (!translation) return;
    const block = firstTranslationBlockOnPage(translation.blocks, pageIndex);
    if (!block) return;
    setSelectedBlockId(block.sourceBlockId);
    const page = translationResultPageRefs.current.get(pageIndex);
    if (translationResultScrollRef.current && page) {
      scrollPdfPage(translationResultScrollRef.current, page);
    }
  }

  function scrollToPdfPage(pageIndex: number) {
    const container = pdfScrollRef.current;
    const page = pdfPageRefs.current.get(pageIndex);
    if (container && page) scrollPdfPage(container, page);
  }

  function goToPage(pageIndex: number) {
    const next = Math.max(0, Math.min(Math.max(pdfPageCount - 1, 0), pageIndex));
    const container = pdfScrollRef.current;
    const current = pdfPageRefs.current.get(currentPage);
    const target = pdfPageRefs.current.get(next);
    const currentTop = container && current
      ? container.scrollTop + current.getBoundingClientRect().top - container.getBoundingClientRect().top
      : 0;
    const ratio = container && current
      ? Math.min(Math.max((container.scrollTop - currentTop) / Math.max(current.offsetHeight, 1), 0), 1)
      : 0;
    setCurrentPage(next);
    if (container && target) {
      const targetTop = container.scrollTop + target.getBoundingClientRect().top - container.getBoundingClientRect().top;
      container.scrollTo({ top: targetTop + ratio * target.offsetHeight, behavior: "smooth" });
    }
    if (mode === "extraction") scrollExtractionToPage(next);
    else {
      scrollTranslationPageAtRatio(translationResultScrollRef.current, translationResultPageRefs.current.get(next), ratio);
      if (translationSourceMode === "extraction") {
        scrollTranslationPageAtRatio(translationSourceScrollRef.current, translationSourcePageRefs.current.get(next), ratio);
      }
    }
  }

  function scrollTranslationPageAtRatio(
    container: HTMLDivElement | null,
    page: HTMLElement | undefined,
    ratio: number
  ) {
    if (!container || !page) return;
    const top = container.scrollTop + page.getBoundingClientRect().top - container.getBoundingClientRect().top;
    container.scrollTo({ top: top + ratio * page.offsetHeight, behavior: "smooth" });
  }

  function synchronizePageScroll(
    sourceContainer: HTMLDivElement,
    sourcePage: HTMLElement,
    targetContainer: HTMLDivElement | null,
    targetPage: HTMLElement | undefined
  ) {
    if (!translationScrollSyncRef.current || !targetContainer || !targetPage) return;
    const sourceTop = sourceContainer.scrollTop + sourcePage.getBoundingClientRect().top - sourceContainer.getBoundingClientRect().top;
    const targetTop = targetContainer.scrollTop + targetPage.getBoundingClientRect().top - targetContainer.getBoundingClientRect().top;
    synchronizedScrollRef.current = true;
    targetContainer.scrollTo({
      top: relativePageOffset(
        sourceContainer.scrollTop,
        sourceTop,
        sourcePage.offsetHeight,
        targetTop,
        targetPage.offsetHeight
      )
    });
    requestAnimationFrame(() => requestAnimationFrame(() => {
      synchronizedScrollRef.current = false;
    }));
  }

  function submitPageInput() {
    const pageNumber = normalizePageNumber(pageInput, pdfPageCount);
    if (pageNumber === null) {
      setPageInput(String(currentPage + 1));
      return;
    }
    goToPage(pageNumber - 1);
  }

  function handlePdfScroll() {
    if (synchronizedScrollRef.current || pdfScrollFrameRef.current !== null) return;
    pdfScrollFrameRef.current = requestAnimationFrame(() => {
      pdfScrollFrameRef.current = null;
      if (synchronizedScrollRef.current) return;
      const container = pdfScrollRef.current;
      if (!container) return;
      const pageIndex = pageAtViewportMidpoint(container, pdfPageRefs.current);
      if (pageIndex === null) return;
      if (pageIndex !== currentPage) {
        setCurrentPage(pageIndex);
        if (mode === "extraction") scrollExtractionToPage(pageIndex);
      }
      if (mode !== "extraction" && translationSourceMode === "pdf") {
        const sourcePage = pdfPageRefs.current.get(pageIndex);
        if (sourcePage) synchronizePageScroll(
          container,
          sourcePage,
          translationResultScrollRef.current,
          translationResultPageRefs.current.get(pageIndex)
        );
      }
    });
  }

  function handleTranslationScroll(side: "source" | "result") {
    if (synchronizedScrollRef.current || translationScrollFrameRef.current !== null) return;
    translationScrollFrameRef.current = requestAnimationFrame(() => {
      translationScrollFrameRef.current = null;
      if (synchronizedScrollRef.current) return;
      const sourceContainer = side === "source"
        ? translationSourceScrollRef.current
        : translationResultScrollRef.current;
      const sourcePages = side === "source"
        ? translationSourcePageRefs.current
        : translationResultPageRefs.current;
      if (!sourceContainer) return;
      const pageIndex = pageAtViewportMidpoint(sourceContainer, sourcePages);
      const sourcePage = pageIndex === null ? undefined : sourcePages.get(pageIndex);
      if (pageIndex === null || !sourcePage) return;
      setCurrentPage(pageIndex);
      if (side === "source") {
        synchronizePageScroll(
          sourceContainer,
          sourcePage,
          translationResultScrollRef.current,
          translationResultPageRefs.current.get(pageIndex)
        );
      } else if (translationSourceMode === "pdf") {
        synchronizePageScroll(
          sourceContainer,
          sourcePage,
          pdfScrollRef.current,
          pdfPageRefs.current.get(pageIndex)
        );
      } else {
        synchronizePageScroll(
          sourceContainer,
          sourcePage,
          translationSourceScrollRef.current,
          translationSourcePageRefs.current.get(pageIndex)
        );
      }
    });
  }

  function changeTranslationSourceMode(next: TranslationSourceMode) {
    setTranslationSourceMode(next);
    requestAnimationFrame(() => {
      if (next === "pdf") {
        scrollToPdfPage(currentPage);
        return;
      }
      const block = translation && firstTranslationBlockOnPage(translation.blocks, currentPage);
      const source = block && globalThis.document.getElementById(
        `translation-source-${block.sourceBlockId}`
      );
      if (translationSourceScrollRef.current && source) {
        scrollPdfPage(translationSourceScrollRef.current, source);
      }
    });
  }

  async function runAction(name: string, action: () => Promise<void>) {
    setBusy(name);
    setError("");
    try {
      await action();
    } catch (caught) {
      setError(caught instanceof Error ? t(caught.message) : t("요청을 처리하지 못했습니다."));
    } finally {
      setBusy(null);
    }
  }

  function replaceSourceBlock(updated: OcrBlock) {
    setExtraction((current) => current && ({
      ...current,
      pages: current.pages.map((page) => ({
        ...page,
        blocks: page.blocks.map((block) => block.blockId === updated.blockId ? updated : block)
      }))
    }));
  }

  function cancelSourceEdit(blockId: string) {
    setEditingBlockId(null);
    setSourceDrafts((drafts) => {
      const next = { ...drafts };
      delete next[blockId];
      return next;
    });
    setSourceTypeDrafts((drafts) => {
      const next = { ...drafts };
      delete next[blockId];
      return next;
    });
    setSourceRoleDrafts((drafts) => {
      const next = { ...drafts };
      delete next[blockId];
      return next;
    });
    setSplitOffsets((items) => {
      const next = { ...items };
      delete next[blockId];
      return next;
    });
  }

  async function saveSourceBlock(block: OcrBlock) {
    const text = sourceDrafts[block.blockId] ?? block.text;
    const type = sourceTypeDrafts[block.blockId] ?? block.type;
    const role = sourceRoleDrafts[block.blockId] ?? block.role;
    if (text === block.text && type === block.type && role === block.role) return;
    await runAction(`source-${block.blockId}`, async () => {
      const updated = await api.updateExtractionBlock(document.id, block.blockId, {
        text,
        type,
        role
      }) as OcrBlock;
      replaceSourceBlock(updated);
      setSourceDrafts((drafts) => {
        const next = { ...drafts };
        delete next[block.blockId];
        return next;
      });
      setSourceTypeDrafts((drafts) => {
        const next = { ...drafts };
        delete next[block.blockId];
        return next;
      });
      setSourceRoleDrafts((drafts) => {
        const next = { ...drafts };
        delete next[block.blockId];
        return next;
      });
      setEditingBlockId(null);
      onStatusChange?.("review_required");
    });
  }

  async function mergeWithNext(block: OcrBlock) {
    const index = mergeableBlocks.findIndex((item) => item.blockId === block.blockId);
    const next = mergeableBlocks[index + 1];
    if (!next) return;
    await runAction(`merge-${block.blockId}`, async () => {
      await api.mergeExtractionBlocks(document.id, block.blockId, next.blockId);
      setEditingBlockId(null);
      await refresh();
      onStatusChange?.("review_required");
    });
  }

  async function splitBlock(block: OcrBlock) {
    const offset = splitOffsets[block.blockId];
    if (!offset || offset >= (sourceDrafts[block.blockId] ?? block.text).length) return;
    await runAction(`split-${block.blockId}`, async () => {
      await api.splitExtractionBlock(document.id, block.blockId, offset);
      setSourceDrafts({});
      setSourceTypeDrafts({});
      setSourceRoleDrafts({});
      setEditingBlockId(null);
      await refresh();
      onStatusChange?.("review_required");
    });
  }

  async function completeReview() {
    await runAction("review", async () => {
      const completed = await api.completeExtractionReview(document.id);
      setExtraction((current) => current && { ...current, reviewComplete: true });
      setReviewPromptCount(0);
      onStatusChange?.(completed.status);
      await refresh();
    });
  }

  function openTranslationTab() {
    const nextMode = translationTabMode(sourceReady);
    setMode(nextMode);
    if (nextMode === "extraction") setReviewPromptCount((count) => count + 1);
  }

  async function startTranslation(
    language: LanguageCode = targetLanguage,
    force = false,
    sourceLanguage: LanguageCode = effectiveSourceLanguage,
    sourceTranslationId: string | null = selectedTranslationSource.translationId
  ) {
    const existing = translationTabs.find((item) =>
      item.targetLanguage === language &&
      item.sourceLanguage === sourceLanguage &&
      (item.sourceTranslationId ?? null) === sourceTranslationId
    );
    if (existing && !force) {
      setMode(`translation:${existing.id}`);
      return;
    }
    await runAction("translation", async () => {
      const created = await api.startTranslation(
        document.id,
        language,
        sourceLanguage,
        sourceTranslationId ?? undefined
      );
      setTranslations([created, ...translations.filter((item) => item.id !== created.id)]);
      setMode(`translation:${created.id}`);
      onStatusChange?.("translate_queued");
      await refresh();
    });
  }

  async function saveTranslationBlock(blockId: string, confirmedText?: string) {
    if (!translation) return;
    const text = confirmedText ?? translationDrafts[blockId] ?? "";
    if (!text.trim()) return;
    await runAction(`translation-${blockId}`, async () => {
      await api.updateTranslationBlock(translation.id, blockId, text);
      setTranslationDrafts((drafts) => {
        const next = { ...drafts };
        delete next[blockId];
        return next;
      });
      setEditingTranslationBlockId(null);
      await refresh();
    });
  }

  function cancelTranslationEdit(blockId: string) {
    setEditingTranslationBlockId(null);
    setTranslationDrafts((drafts) => {
      const next = { ...drafts };
      delete next[blockId];
      return next;
    });
  }

  async function retryTranslation() {
    if (!translation) return;
    await runAction("retry", async () => {
      setTranslations([await api.retryTranslation(translation.id)]);
      await refresh();
    });
  }

  async function completeTranslationReview() {
    if (!translation) return;
    await runAction("translation-review", async () => {
      await api.completeTranslationReview(translation.id);
      await refresh();
    });
  }

  async function retryExtraction() {
    if (!currentJob || !canRetryExtraction(currentJob)) return;
    await runAction("extraction-retry", async () => {
      const retried = await api.retryProcessingJob(currentJob.id);
      setJobs((items) => replaceProcessingJob(items, retried));
    });
  }

  async function includeAuxiliaryTranslationBlocks() {
    if (!translation) return;
    await runAction("auxiliary-translation", async () => {
      const updated = await api.includeAuxiliaryTranslationBlocks(translation.id);
      setTranslations((items) => items.map((item) =>
        item.id === updated.id ? updated : item
      ));
      await refresh();
    });
  }

  function toggleDownloadMenu() {
    setDownloadMenuOpen((open) => {
      if (!open) setSelectedDownloadKeys(availableDownloads.map((item) => item.key));
      return !open;
    });
  }

  function toggleDownload(key: string) {
    setSelectedDownloadKeys((keys) => keys.includes(key)
      ? keys.filter((item) => item !== key)
      : [...keys, key]);
  }

  async function downloadSelected(zip: boolean) {
    const selected = availableDownloads.filter((item) => selectedDownloadKeys.includes(item.key));
    if (!selected.length) return;
    await runAction("download", async () => {
      if (zip) {
        const params = new URLSearchParams();
        for (const item of selected) params.append("file", item.key);
        if (includeHeadersFooters) params.set("include_headers_footers", "true");
        await downloadFromApi(
          `/api/documents/${document.id}/exports/archive.zip?${params}`,
          `${baseName}.zip`
        );
      } else {
        for (const item of selected) await downloadFromApi(item.url, item.filename);
      }
      setDownloadMenuOpen(false);
    });
  }

  const baseName = document.original_filename.replace(/\.pdf$/i, "");
  const showPdfPane = mode === "extraction" || translationSourceMode === "pdf";
  const translationSourceToggle = mode !== "extraction" && (
    <div className="translation-source-toggle" role="group" aria-label={t("왼쪽 원문 보기")}>
      <button
        className={translationSourceMode === "pdf" ? "active" : ""}
        type="button"
        onClick={() => changeTranslationSourceMode("pdf")}
      >PDF</button>
      <button
        className={translationSourceMode === "extraction" ? "active" : ""}
        type="button"
        onClick={() => changeTranslationSourceMode("extraction")}
      >{translation?.sourceTranslationId
          ? t("{language} 번역본", { language: languageTabLabels[translation.sourceLanguage] })
          : t("추출 원문")}</button>
    </div>
  );

  return (
    <div className="document-workflow">
      <div className="workflow-toolbar">
        <div className="workflow-tabs" role="tablist" aria-label={t("문서 작업 단계")}>
          <button
            className={mode === "extraction" ? "active" : ""}
            type="button"
            onClick={() => setMode("extraction")}
          >{t("추출 원문")}</button>
          <button
            className={mode === "translation" ? "active" : ""}
            type="button"
            onClick={openTranslationTab}
          >{t("번역")}</button>
          {translationTabs.map((item) => (
            <button
              className={mode === `translation:${item.id}` ? "active" : ""}
              key={item.id}
              type="button"
              onClick={() => setMode(`translation:${item.id}`)}
            >
              {languageTabLabels[item.targetLanguage]}
              {translationTabs.some((other) =>
                other.id !== item.id && other.targetLanguage === item.targetLanguage
              ) && ` · ${t("{language} 기준", { language: languageTabLabels[item.sourceLanguage] })}`}
              {(item.status === "queued" || item.status === "running") && (
                <LoaderCircle className="translation-tab-spinner spin" aria-label={t("번역 중")} />
              )}
            </button>
          ))}
        </div>
        <div className="workflow-actions">
          {currentJob && (
            <span className={`job-state ${currentJob.status}`}>
              {currentJob.job_type === "extract" ? t("문서 추출") : t("문서 번역")} · {
                t(jobStatusKey(currentJob.status, currentJob.status_detail))
              }
              {currentJob.status === "running" && currentJob.status_detail !== "model_starting" && ` ${currentJob.progress}%`}
            </span>
          )}
          {currentJob && canRetryExtraction(currentJob) && (
            <button
              className="ghost-button"
              type="button"
              disabled={busy !== null}
              onClick={() => void retryExtraction()}
            >
              <RotateCcw aria-hidden="true" /> {t("추출 재시도")}
            </button>
          )}
          {mode !== "extraction" && translation && (
            <label className="translation-scroll-toggle">
              <input
                type="checkbox"
                checked={translationScrollSync}
                onChange={(event) => {
                  const enabled = event.currentTarget.checked;
                  translationScrollSyncRef.current = enabled;
                  setTranslationScrollSync(enabled);
                }}
              />
              {t("동기 스크롤")}
            </label>
          )}
          <div className="download-menu-wrap">
            <button
              className="ghost-button"
              type="button"
              disabled={busy !== null}
              aria-expanded={downloadMenuOpen}
              onClick={toggleDownloadMenu}
            >
              <Download aria-hidden="true" /> {t("다운로드")}
            </button>
            {downloadMenuOpen && (
              <div className="download-menu">
                <strong>{t("Markdown 옵션")}</strong>
                <label className="download-option">
                  <input
                    type="checkbox"
                    checked={includeHeadersFooters}
                    onChange={(event) => setIncludeHeadersFooters(event.target.checked)}
                  />
                  <span>{t("Markdown에 헤더·푸터 포함")}</span>
                </label>
                <strong className="download-files-title">{t("다운로드할 파일")}</strong>
                {availableDownloads.map((item) => (
                  <label key={item.key}>
                    <input
                      type="checkbox"
                      checked={selectedDownloadKeys.includes(item.key)}
                      onChange={() => toggleDownload(item.key)}
                    />
                    <span>{item.label}</span>
                  </label>
                ))}
                <div className="download-menu-actions">
                  <button
                    className="ghost-button"
                    type="button"
                    disabled={!selectedDownloadKeys.length || busy !== null}
                    onClick={() => void downloadSelected(false)}
                  >{t("개별 파일 다운로드")}</button>
                  <button
                    className="primary-button"
                    type="button"
                    disabled={!selectedDownloadKeys.length || busy !== null}
                    onClick={() => void downloadSelected(true)}
                  >{t("ZIP 폴더로 다운로드")}</button>
                </div>
              </div>
            )}
          </div>
          <button className="ghost-button" type="button" disabled={busy !== null} onClick={() => void refresh()}>
            <RefreshCw aria-hidden="true" /> {t("새로고침")}
          </button>
        </div>
      </div>
      {error && <p className="workflow-error" role="alert"><CircleAlert aria-hidden="true" /> {error}</p>}
      <div className="file-detail-workspace">
        <section className="file-preview-pane">
          {showPdfPane ? (
            <>
          <header>
            <strong>{t("원본 PDF")}</strong>
            <div className="preview-header-actions">
              {translationSourceToggle}
              <div className="page-tools">
              <button
                type="button"
                disabled={pdfPageCount === 0 || currentPage === 0}
                onClick={() => goToPage(currentPage - 1)}
                aria-label={t("이전 페이지")}
              >‹</button>
              <label className="page-number-control">
                <span className="sr-only">{t("페이지 번호")}</span>
                <input
                  aria-label={t("페이지 번호")}
                  type="number"
                  min={1}
                  max={Math.max(pdfPageCount, 1)}
                  value={pageInput}
                  onChange={(event) => setPageInput(event.target.value)}
                  onBlur={() => setPageInput(String(currentPage + 1))}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      submitPageInput();
                    }
                  }}
                />
                <span>/ {pdfPageCount || "–"}</span>
              </label>
              <button
                type="button"
                disabled={pdfPageCount === 0 || currentPage >= pdfPageCount - 1}
                onClick={() => goToPage(currentPage + 1)}
                aria-label={t("다음 페이지")}
              >›</button>
              <span className="page-tools-divider" aria-hidden="true" />
              <button
                type="button"
                disabled={zoomPercent <= 50}
                onClick={() => setZoomPercent((current) => clampZoom(current - 10))}
                aria-label={t("PDF 축소")}
              >−</button>
              <output aria-label={t("현재 배율")}>{zoomPercent}%</output>
              <button
                type="button"
                disabled={zoomPercent >= 200}
                onClick={() => setZoomPercent((current) => clampZoom(current + 10))}
                aria-label={t("PDF 확대")}
              >+</button>
              </div>
            </div>
          </header>
          <div className="workflow-pdf-scroll" ref={pdfScrollRef} onScroll={handlePdfScroll}>
            <Document
              file={`/api/documents/${document.id}/file`}
              onLoadSuccess={({ numPages }) => setPdfPageCount(numPages)}
              loading={<div className="workflow-empty"><LoaderCircle className="spin" /> {t("PDF를 불러오는 중입니다.")}</div>}
              error={<div className="workflow-empty">{t("PDF 미리보기를 불러오지 못했습니다.")}</div>}
            >
              {Array.from({ length: pdfPageCount }, (_, pageIndex) => (
                <div
                  className="pdf-page"
                  key={pageIndex}
                  ref={(node) => {
                    if (node) pdfPageRefs.current.set(pageIndex, node);
                    else pdfPageRefs.current.delete(pageIndex);
                  }}
                >
                  <div className="page-number-label">Page {pageIndex + 1}</div>
                  <div className="pdf-page-canvas">
                    <Page
                      pageNumber={pageIndex + 1}
                      width={Math.round(650 * zoomPercent / 100)}
                      renderTextLayer={false}
                      renderAnnotationLayer={false}
                    />
                    <div className="overlay-layer">
                      {allBlocks.flatMap((block) => block.segments
                        .filter((segment) => segment.pageIndex === pageIndex)
                        .map((segment, segmentIndex) => {
                          const [x1, y1, x2, y2] = segment.bbox;
                          return (
                            <button
                              className={`block-overlay ${isBlockHighlighted(block.blockId, selectedBlockId, hoveredBlockId) ? "selected" : ""}`}
                              id={`pdf-block-${block.blockId}-${pageIndex}-${segmentIndex}`}
                              key={`${block.blockId}-${segmentIndex}`}
                              type="button"
                              style={{
                                left: `${x1 / 10}%`,
                                top: `${y1 / 10}%`,
                                width: `${(x2 - x1) / 10}%`,
                                height: `${(y2 - y1) / 10}%`
                              }}
                              onClick={() => mode === "extraction"
                                ? selectBlock(block.blockId, pageIndex, "pdf")
                                : selectTranslationBlock(block.blockId, pageIndex, "source")}
                              onMouseEnter={() => setHoveredBlockId(block.blockId)}
                              onMouseLeave={() => setHoveredBlockId(null)}
                              aria-label={t("추출 블록 {blockId}", { blockId: block.blockId })}
                            />
                          );
                        }))}
                    </div>
                  </div>
                </div>
              ))}
            </Document>
          </div>
            </>
          ) : (
            <>
              <header>
                <strong>{translation?.sourceTranslationId
                  ? t("{language} 번역본", { language: t(languageLabels[translation.sourceLanguage]) })
                  : t("추출 원문")}</strong>
                {translationSourceToggle}
              </header>
              <div
                className="result-scroll translation-source-pane"
                ref={translationSourceScrollRef}
                onScroll={() => handleTranslationScroll("source")}
              >
                {translation ? groupedTranslationPages.map((page) => (
                  <section
                    className="translation-page"
                    key={page.pageIndex}
                    ref={(node) => {
                      if (node) translationSourcePageRefs.current.set(page.pageIndex, node);
                      else translationSourcePageRefs.current.delete(page.pageIndex);
                    }}
                  >
                    <div className="translation-page-label">Page {page.pageIndex + 1}</div>
                    {page.blocks.map((block) => {
                      const sourceBlock = sourceBlocksById.get(block.sourceBlockId);
                      return (
                        <article
                          className={`review-block ${isBlockHighlighted(block.sourceBlockId, selectedBlockId, hoveredBlockId) ? "selected" : ""}`}
                          id={`translation-source-${block.sourceBlockId}`}
                          key={block.translationBlockId}
                          onMouseEnter={() => setHoveredBlockId(block.sourceBlockId)}
                          onMouseLeave={() => setHoveredBlockId(null)}
                          onClick={() => selectTranslationBlock(
                            block.sourceBlockId,
                            block.pageIndex,
                            "source"
                          )}
                        >
                          {sourceBlock ? (
                            <SourceBlockPreview block={{ ...sourceBlock, text: block.sourceText }} />
                          ) : (
                            <p className="translation-preview">{block.sourceText}</p>
                          )}
                        </article>
                      );
                    })}
                  </section>
                )) : sourceBlocks.map((block) => (
                  <article className="review-block" key={block.blockId}>
                    <SourceBlockPreview block={block} />
                  </article>
                ))}
              </div>
            </>
          )}
        </section>
        <section className="file-result-pane">
          {mode === "extraction" ? (
            <>
              <header className="result-pane-header">
                <strong>{t("추출 원문")}</strong>
                <div className="review-complete-actions">
                  {reviewPromptCount > 0 && !sourceReady && (
                    <span className="review-required-hint" role="status">
                      {t("번역 전에 검토 완료를 눌러주세요.")}
                    </span>
                  )}
                  {!sourceReady && (
                    <button
                      className="primary-button"
                      ref={reviewCompleteButtonRef}
                      type="button"
                      disabled={!canCompleteExtractionReview(
                        sourceBlocks.length,
                        reviewComplete,
                        hasUnsavedSource,
                        busy
                      )}
                      onClick={() => void completeReview()}
                    >{t("검토 완료")}</button>
                  )}
                </div>
              </header>
              {sourceBlocks.length > 0 && (
                <label className="block-search">
                  <FileSearch aria-hidden="true" />
                  <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t("추출 문단 검색")} />
                </label>
              )}
              <div className="result-scroll" ref={resultScrollRef}>
                {loading ? (
                  <div className="workflow-empty">
                    <LoaderCircle className="spin" />
                    <strong>{t("추출 상태 확인 중")}</strong>
                    <p>{t("추출 상태를 확인하는 중입니다.")}</p>
                  </div>
                ) : sourceBlocks.length === 0 ? (
                  <div className="workflow-empty">
                    <FileSearch aria-hidden="true" />
                    <strong>{t("추출 대기")}</strong>
                    <p>{t("업로드와 작업 등록은 완료되었습니다. 추출 작업자가 처리하면 실제 산출물이 여기에 표시됩니다.")}</p>
                  </div>
                ) : filteredBlocks.length === 0 ? (
                  <div className="workflow-empty">{t("검색 결과가 없습니다.")}</div>
                ) : filteredBlocks.map((block) => {
                  const draft = sourceDrafts[block.blockId] ?? block.text;
                  const type = sourceTypeDrafts[block.blockId] ?? block.type;
                  const role = sourceRoleDrafts[block.blockId] ?? block.role;
                  const splitOffset = splitOffsets[block.blockId] ?? 0;
                  const blockDirty = draft !== block.text || type !== block.type || role !== block.role;
                  const isEditing = editingBlockId === block.blockId;
                  return (
                    <article
                      className={`review-block ${isBlockHighlighted(block.blockId, selectedBlockId, hoveredBlockId) ? "selected" : ""} ${isEditing ? "editing" : ""} ${block.role === "discarded" ? "discarded" : ""}`}
                      id={`source-${block.blockId}`}
                      key={block.blockId}
                      onMouseEnter={() => setHoveredBlockId(block.blockId)}
                      onMouseLeave={() => setHoveredBlockId(null)}
                      onClick={() => selectBlock(block.blockId, block.segments[0]?.pageIndex ?? 0, "text")}
                    >
                      {isEditing ? (
                        <>
                          <div className="review-block-meta">
                            <select
                              aria-label={t("블록 유형")}
                              value={type}
                              onClick={(event) => event.stopPropagation()}
                              onChange={(event) => setSourceTypeDrafts((items) => ({
                                ...items,
                                [block.blockId]: event.target.value
                              }))}
                            >
                              {[
                                "paragraph",
                                "title",
                                "list",
                                "footnote",
                                "page_header",
                                "page_footer",
                                "page_aside_text",
                                "page_number",
                                "table",
                                "image",
                                "equation"
                              ].map((value) => (
                                <option key={value} value={value}>{value}</option>
                              ))}
                            </select>
                            <select
                              aria-label={t("본문 포함 여부")}
                              value={role}
                              onClick={(event) => event.stopPropagation()}
                              onChange={(event) => setSourceRoleDrafts((items) => ({
                                ...items,
                                [block.blockId]: event.target.value as "content" | "discarded"
                              }))}
                            >
                              <option value="content">{t("본문")}</option>
                              <option value="discarded">{t("제외")}</option>
                            </select>
                          </div>
                          <textarea
                            value={draft}
                            onChange={(event) => setSourceDrafts((items) => ({ ...items, [block.blockId]: event.target.value }))}
                            onSelect={(event) => recordBlockSelection(
                              event,
                              block.blockId,
                              setSplitOffsets
                            )}
                            onClick={(event) => event.stopPropagation()}
                          />
                          <div className="review-block-actions">
                            <button
                              className="ghost-button"
                              type="button"
                              disabled={role !== "content" || blockDirty || !splitOffset || splitOffset >= draft.length || busy !== null}
                              onClick={() => void splitBlock(block)}
                            >{t("커서에서 나누기")}</button>
                            <button
                              className="ghost-button"
                              type="button"
                              disabled={role !== "content" || Boolean(query.trim()) || blockDirty || mergeableBlocks.findIndex((item) => item.blockId === block.blockId) === mergeableBlocks.length - 1 || busy !== null}
                              onClick={() => void mergeWithNext(block)}
                            >{t("다음 문단과 합치기")}</button>
                            <button
                              className="ghost-button"
                              type="button"
                              disabled={busy !== null}
                              onClick={(event) => {
                                event.stopPropagation();
                                cancelSourceEdit(block.blockId);
                              }}
                            >{t("취소")}</button>
                            <button
                              className="secondary-button"
                              type="button"
                              disabled={!blockDirty || busy !== null}
                              onClick={() => void saveSourceBlock(block)}
                            ><Save aria-hidden="true" /> {t("저장")}</button>
                          </div>
                        </>
                      ) : (
                        <>
                          <button
                            className="ghost-button review-block-edit"
                            type="button"
                            disabled={busy !== null || editingBlockId !== null}
                            onClick={(event) => {
                              event.stopPropagation();
                              selectBlock(block.blockId, block.segments[0]?.pageIndex ?? 0, "text");
                              setEditingBlockId(block.blockId);
                            }}
                          >{t("수정")}</button>
                          <SourceBlockPreview block={block} />
                        </>
                      )}
                    </article>
                  );
                })}
              </div>
            </>
          ) : (
            <>
              <header className="result-pane-header">
                <strong>{translation
                  ? t("{language} 번역", { language: t(languageLabels[translation.targetLanguage]) })
                  : t("새 번역")}</strong>
                {translation && (
                  translation.status === "review_required" ||
                  hasRetryableTranslationBlocks(translation)
                ) && (
                  <div className="review-complete-actions">
                    {hasRetryableTranslationBlocks(translation) && (
                      <button
                        className="ghost-button"
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void retryTranslation()}
                      >
                        <RotateCcw aria-hidden="true" /> {t("실패 문단 재시도")}
                      </button>
                    )}
                    {translation.status === "review_required" && (
                      <button
                        className="primary-button"
                        type="button"
                        disabled={busy !== null || !canCompleteTranslationReview(
                          translation,
                          editingTranslationBlockId !== null
                        )}
                        onClick={() => void completeTranslationReview()}
                      >{t("검토 완료")}</button>
                    )}
                  </div>
                )}
              </header>
              {!translation ? (
                <div className="workflow-empty translation-start">
                  <Languages aria-hidden="true" />
                  <strong>{sourceReady ? t("번역 언어를 선택하세요.") : t("검토 완료 후 번역을 시작하세요.")}</strong>
                  <label>
                    <span>{t("번역 기준")}</span>
                    <select
                      value={selectedTranslationSource.key}
                      onChange={(event) => {
                        const source = translationSources.find((item) => item.key === event.target.value);
                        if (!source) return;
                        setTranslationSourceKey(source.key);
                        if (source.language === targetLanguage) setTargetLanguage(fallbackTarget(source.language));
                      }}
                    >
                      {translationSources.map((source) => (
                        <option key={source.key} value={source.key}>{source.label}</option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span>{t("대상 언어")}</span>
                    <select value={targetLanguage} onChange={(event) => setTargetLanguage(event.target.value as LanguageCode)}>
                      {targetLanguageOptions(effectiveSourceLanguage).map(({ code, disabled }) => (
                        <option disabled={disabled} key={code} value={code}>
                          {t(languageLabels[code])}{disabled && t(" (기준 언어)")}
                        </option>
                      ))}
                    </select>
                  </label>
                  <button
                    className="primary-button"
                    type="button"
                    disabled={sourceBlocks.length === 0 || !sourceReady || hasUnsavedSource || busy !== null}
                    onClick={() => void startTranslation()}
                  >{existingTargetTranslation ? t("기존 결과 열기") : t("번역 작업 등록")}</button>
                </div>
              ) : (
                <div
                  className="result-scroll translation-blocks"
                  ref={translationResultScrollRef}
                  onScroll={() => handleTranslationScroll("result")}
                >
                  <div className="translation-summary">
                    <span>{t(languageLabels[translation.sourceLanguage])} → {t(languageLabels[translation.targetLanguage])}</span>
                    {translation.hasMissingAuxiliaryBlocks && (
                      <button
                        className="ghost-button"
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void includeAuxiliaryTranslationBlocks()}
                      >{t("헤더·푸터 추가 번역")}</button>
                    )}
                    {translation.status === "stale" && sourceReady && (
                      <button className="ghost-button" type="button" disabled={busy !== null} onClick={() => void startTranslation(
                        translation.targetLanguage,
                        true,
                        translation.sourceLanguage,
                        translation.sourceTranslationId
                      )}>
                        <RefreshCw aria-hidden="true" /> {t("새 원문으로 다시 번역")}
                      </button>
                    )}
                  </div>
                  {groupedTranslationPages.map((page) => (
                    <section
                      className="translation-page"
                      key={page.pageIndex}
                      ref={(node) => {
                        if (node) translationResultPageRefs.current.set(page.pageIndex, node);
                        else translationResultPageRefs.current.delete(page.pageIndex);
                      }}
                    >
                      <div className="translation-page-label">Page {page.pageIndex + 1}</div>
                      {page.blocks.map((block) => {
                        const sourceBlock = sourceBlocksById.get(block.sourceBlockId);
                        const draft = translationDrafts[block.translationBlockId] ?? translationDraftForEdit(block);
                        const isEditing = editingTranslationBlockId === block.translationBlockId;
                        const requiresConfirmation = block.status === "failed";
                        const isGemma4Draft = isGemma4ReviewBlock(block);
                        return (
                      <article
                        className={`review-block translation-block ${block.status} ${sourceBlock?.role === "discarded" ? "discarded" : ""} ${isBlockHighlighted(block.sourceBlockId, selectedBlockId, hoveredBlockId) ? "selected" : ""} ${isEditing ? "editing" : ""}`}
                        id={`translation-result-${block.sourceBlockId}`}
                        key={block.translationBlockId}
                        onMouseEnter={() => setHoveredBlockId(block.sourceBlockId)}
                        onMouseLeave={() => setHoveredBlockId(null)}
                        onClick={() => selectTranslationBlock(
                          block.sourceBlockId,
                          block.pageIndex,
                          "translation"
                        )}
                      >
                        {isEditing ? (
                          <>
                            <textarea
                              value={draft}
                              onChange={(event) => setTranslationDrafts((items) => ({
                                ...items,
                                [block.translationBlockId]: event.target.value
                              }))}
                              onClick={(event) => event.stopPropagation()}
                            />
                            <div className="review-block-actions">
                              {block.isUserEdited && <span>{t("사용자 수정")}</span>}
                              <button
                                className="ghost-button"
                                type="button"
                                disabled={busy !== null}
                                onClick={(event) => {
                                  event.stopPropagation();
                                  cancelTranslationEdit(block.translationBlockId);
                                }}
                              >{t("취소")}</button>
                              <button
                                className="secondary-button"
                                type="button"
                                disabled={
                                  !draft.trim() ||
                                  busy !== null ||
                                  (!requiresConfirmation && draft === (block.translatedText ?? ""))
                                }
                                onClick={() => void saveTranslationBlock(
                                  block.translationBlockId,
                                  draft
                                )}
                              >
                                {!requiresConfirmation && <Save aria-hidden="true" />}
                                {t(requiresConfirmation ? "확인" : "저장")}
                              </button>
                            </div>
                          </>
                        ) : (
                          <>
                            {requiresConfirmation ? (
                              <div className="translation-block-review-actions">
                                <button
                                  className="ghost-button"
                                  type="button"
                                  disabled={busy !== null || editingTranslationBlockId !== null}
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    setEditingTranslationBlockId(block.translationBlockId);
                                  }}
                                >{t("수정")}</button>
                                <button
                                  className="secondary-button"
                                  type="button"
                                  disabled={!block.translatedText?.trim() || busy !== null}
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    void saveTranslationBlock(
                                      block.translationBlockId,
                                      block.translatedText ?? ""
                                    );
                                  }}
                                >{t("확인")}</button>
                              </div>
                            ) : block.translatedText && block.status !== "stale" && (
                              <button
                                className="ghost-button review-block-edit"
                                type="button"
                                disabled={busy !== null || editingTranslationBlockId !== null}
                                onClick={(event) => {
                                  event.stopPropagation();
                                  setEditingTranslationBlockId(block.translationBlockId);
                                }}
                              >{t("수정")}</button>
                            )}
                            {block.translatedText && sourceBlock ? (
                              <SourceBlockPreview block={{ ...sourceBlock, text: block.translatedText }} />
                            ) : (
                              <p className="translation-preview">
                                {block.translatedText ?? block.errorMessage ?? t("번역 대기 중")}
                              </p>
                            )}
                            {(block.status !== "completed" || block.isUserEdited) && (
                              <div className="translation-block-status">
                                {block.status === "failed" ? `${t("번역 실패")}${
                                  isGemma4Draft ? ` · ${t("사용자 확인 필요")}` : ""
                                }` :
                                  block.status === "stale" ? t("원문 변경됨") :
                                    block.status === "running" ? t("번역 중") :
                                      block.status === "queued" ? t("번역 대기") : ""}
                                {block.isUserEdited && ` · ${t("사용자 수정")}`}
                              </div>
                            )}
                          </>
                        )}
                      </article>
                        );
                      })}
                    </section>
                  ))}
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}
