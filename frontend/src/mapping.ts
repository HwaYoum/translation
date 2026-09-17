import type { OcrBlock, PdfSegment } from "./types";

export function segmentsForBlock(block: OcrBlock): PdfSegment[] {
  return block.segments;
}

export function editableBlocks(blocks: OcrBlock[]): OcrBlock[] {
  return blocks.filter((block) => block.editable && block.role === "content");
}
