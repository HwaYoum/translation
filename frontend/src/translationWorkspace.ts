import type {
  DocumentRecord,
  LanguageCode,
  ProcessingJob,
  TranslationBlock,
  TranslationDocument
} from "./types";
import { translate, type UiLanguage } from "./i18n";

export interface DownloadItem {
  key: string;
  label: string;
  url: string;
  filename: string;
}

export interface TranslationSourceOption {
  key: string;
  label: string;
  language: LanguageCode;
  translationId: string | null;
}

export const languageCodes: LanguageCode[] = ["sv", "en", "ko"];
const languageNames: Record<LanguageCode, string> = {
  sv: "Swedish",
  en: "English",
  ko: "Korean"
};

export function targetLanguageOptions(sourceLanguage: LanguageCode) {
  return languageCodes.map((code) => ({
    code,
    disabled: code === sourceLanguage
  }));
}

export function translationTabMode(reviewComplete: boolean) {
  return reviewComplete ? "translation" as const : "extraction" as const;
}

function lineageKey(translation: TranslationDocument) {
  const source = translation.sourceTranslationId ?? `extraction:${translation.sourceLanguage}`;
  return `${source}:${translation.targetLanguage}`;
}

export function isTranslationExportable(translation: TranslationDocument) {
  return translation.status === "completed" && translation.blocks.length > 0 &&
    translation.blocks.every((block) => block.status === "completed");
}

export function hasFailedTranslationBlocks(translation: TranslationDocument) {
  return translation.blocks.some((block) => block.status === "failed");
}

export function isGemma4ReviewBlock(block: TranslationBlock) {
  return block.status === "failed" && block.translatedText !== null;
}

export function isRetryableTranslationBlock(block: TranslationBlock) {
  return block.status === "failed" && block.translatedText === null;
}

export function hasRetryableTranslationBlocks(translation: TranslationDocument) {
  return translation.blocks.some(isRetryableTranslationBlock);
}

export function translationDraftForEdit(block: TranslationBlock) {
  return block.translatedText ?? "";
}

export function canCompleteTranslationReview(
  translation: TranslationDocument,
  isEditing: boolean
) {
  return !isEditing && translation.status === "review_required" &&
    translation.blocks.length > 0 &&
    translation.blocks.every(
      (block) => block.status === "completed" && block.translatedText !== null
    );
}

export function latestTranslationTabs(translations: TranslationDocument[]) {
  const latestByLineage = new Map<string, TranslationDocument>();
  for (const translation of translations) {
    const key = lineageKey(translation);
    if (!latestByLineage.has(key)) {
      latestByLineage.set(key, translation);
    }
  }
  return [...latestByLineage.values()].reverse();
}

export interface TranslationDownloadLineage {
  json: TranslationDocument;
  markdown: TranslationDocument | null;
}

/**
 * Per lineage, pick the diagnostics JSON and the exportable Markdown
 * independently. A newer failed translation must not hide either its own JSON
 * or an older, fully completed Markdown export from the same lineage.
 */
export function translationDownloadLineages(
  translations: TranslationDocument[]
): TranslationDownloadLineage[] {
  const byLineage = new Map<string, TranslationDownloadLineage>();
  for (const translation of translations) {
    const key = lineageKey(translation);
    const existing = byLineage.get(key);
    const exportable = isTranslationExportable(translation);
    if (!existing) {
      byLineage.set(key, { json: translation, markdown: exportable ? translation : null });
    } else if (!existing.markdown && exportable) {
      existing.markdown = translation;
    }
  }
  return [...byLineage.values()].reverse();
}

export function translationSourceOptions(
  extractionLanguage: LanguageCode,
  translations: TranslationDocument[],
  uiLanguage: UiLanguage = "ko"
): TranslationSourceOption[] {
  const options: TranslationSourceOption[] = [{
    key: "extraction",
    label: translate(uiLanguage, "추출 원문 · {language}", {
      language: languageNames[extractionLanguage]
    }),
    language: extractionLanguage,
    translationId: null
  }];
  for (const translation of latestTranslationTabs(translations)) {
    if (!isTranslationExportable(translation)) continue;
    options.push({
      key: `translation:${translation.id}`,
      label: translate(uiLanguage, "{language} 번역본", {
        language: languageNames[translation.targetLanguage]
      }),
      language: translation.targetLanguage,
      translationId: translation.id
    });
  }
  return options;
}

export function shouldPollWorkspace(
  jobs: ProcessingJob[],
  translations: TranslationDocument[]
) {
  return jobs.some((job) => job.status === "queued" || job.status === "running") ||
    translations.some(
      (translation) => translation.status === "queued" || translation.status === "running"
    );
}

export function canRetryExtraction(job: ProcessingJob) {
  return job.job_type === "extract" && job.status === "failed";
}

export function replaceProcessingJob(jobs: ProcessingJob[], retried: ProcessingJob) {
  return jobs.map((job) => job.id === retried.id ? retried : job);
}

export function isResolvedTranslationFailureJob(
  job: ProcessingJob,
  translations: TranslationDocument[]
) {
  if (
    job.status !== "failed" ||
    !job.job_type.startsWith("translate_") ||
    !job.translation_id
  ) return false;
  const translation = translations.find((item) => item.id === job.translation_id);
  return translation !== undefined && translation.status !== "failed";
}

export function documentStatusFromTranslations(translations: TranslationDocument[]) {
  const status = translations[0]?.status;
  if (status === "queued") return "translate_queued";
  if (status === "running") return "translating";
  if (status === "review_required") return "translation_review_required";
  if (status === "completed") return "completed";
  if (status === "failed") return "failed";
  return null;
}

export function firstTranslationBlockOnPage(
  blocks: TranslationBlock[],
  pageIndex: number
) {
  return blocks.find((block) => block.pageIndex === pageIndex) ?? null;
}

export function translationPages(
  blocks: TranslationBlock[],
  sourceOrder: Map<string, number> = new Map()
) {
  const pages = new Map<number, TranslationBlock[]>();
  const ordered = [...blocks].sort((left, right) =>
    left.pageIndex - right.pageIndex ||
    (sourceOrder.get(left.sourceBlockId) ?? Number.MAX_SAFE_INTEGER) -
      (sourceOrder.get(right.sourceBlockId) ?? Number.MAX_SAFE_INTEGER)
  );
  for (const block of ordered) {
    pages.set(block.pageIndex, [...(pages.get(block.pageIndex) ?? []), block]);
  }
  return [...pages].map(([pageIndex, pageBlocks]) => ({
    pageIndex,
    blocks: pageBlocks
  }));
}

export function relativePageOffset(
  sourceScrollTop: number,
  sourcePageTop: number,
  sourcePageHeight: number,
  targetPageTop: number,
  targetPageHeight: number
) {
  const ratio = Math.min(
    Math.max((sourceScrollTop - sourcePageTop) / Math.max(sourcePageHeight, 1), 0),
    1
  );
  return targetPageTop + ratio * targetPageHeight;
}

export function downloadItems(
  document: DocumentRecord,
  reviewComplete: boolean,
  translations: TranslationDocument[],
  uiLanguage: UiLanguage = "ko",
  includeHeadersFooters = false,
  extractionAvailable = reviewComplete
): DownloadItem[] {
  const baseName = document.original_filename.replace(/\.pdf$/i, "");
  const items: DownloadItem[] = [{
    key: "original",
    label: translate(uiLanguage, "원본 PDF · {filename}", {
      filename: document.original_filename
    }),
    url: `/api/documents/${document.id}/file?download=true`,
    filename: document.original_filename
  }];
  if (reviewComplete) {
    items.push({
      key: "reviewed",
      label: translate(uiLanguage, "추출 원문 · reviewed.md"),
      url: `/api/documents/${document.id}/exports/reviewed.md${includeHeadersFooters ? "?include_headers_footers=true" : ""}`,
      filename: `${baseName}.reviewed.md`
    });
  }
  if (extractionAvailable) {
    items.push({
      key: "reviewed-json",
      label: translate(uiLanguage, "추출 원문 · JSON"),
      url: `/api/documents/${document.id}/extraction?download=true`,
      filename: `${baseName}.${document.source_language}.json`
    });
  }
  for (const { json, markdown } of translationDownloadLineages(translations)) {
    if (markdown) {
      items.push({
        key: `translation:${markdown.id}`,
        label: translate(uiLanguage, "{language} 번역 · Markdown", {
          language: languageNames[markdown.targetLanguage]
        }),
        url: `/api/translations/${markdown.id}/exports/translated.md${includeHeadersFooters ? "?include_headers_footers=true" : ""}`,
        filename: `${baseName}.${markdown.sourceLanguage}-${markdown.targetLanguage}.md`
      });
    }
    items.push({
      key: `translation-json:${json.id}`,
      label: translate(uiLanguage, "{language} 번역 · JSON", {
        language: languageNames[json.targetLanguage]
      }),
      url: `/api/translations/${json.id}?download=true`,
      filename: `${baseName}.${json.sourceLanguage}-${json.targetLanguage}.json`
    });
  }
  return items;
}
