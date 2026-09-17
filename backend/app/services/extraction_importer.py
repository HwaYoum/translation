from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import BlockFragment, Document, DocumentBlock, ProcessingJob
from backend.app.services.document_storage import stored_path


@dataclass(frozen=True)
class MinerUResult:
    md_content: str
    middle_json: dict[str, Any]
    content_list: list[dict[str, Any]]
    content_list_v2: list[list[dict[str, Any]]] | None = None


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _normalized_bbox(bbox: list[int], page_size: list[int]) -> list[int]:
    width, height = page_size
    return [
        round(bbox[0] * 1000 / width),
        round(bbox[1] * 1000 / height),
        round(bbox[2] * 1000 / width),
        round(bbox[3] * 1000 / height),
    ]


def _find_middle_block(
    page: dict[str, Any], normalized_bbox: list[int]
) -> dict[str, Any] | None:
    candidates = page["para_blocks"] + page["discarded_blocks"]
    for candidate in candidates:
        candidate_bbox = _normalized_bbox(candidate["bbox"], page["page_size"])
        if max(abs(left - right) for left, right in zip(candidate_bbox, normalized_bbox)) <= 3:
            return candidate
    return None


def _continuation_segments(
    middle_pages: list[dict[str, Any]],
    normalized_pages: list[list[dict[str, Any]]],
    owner_page_index: int,
    middle_block: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not middle_block or not middle_block.get("lines"):
        return []

    lines = middle_block["lines"]
    reset_indexes = [
        index
        for index in range(1, len(lines))
        if lines[index]["bbox"][1] < lines[index - 1]["bbox"][1] - 100
    ]
    segments: list[dict[str, Any]] = []

    for offset, reset_index in enumerate(reset_indexes, start=1):
        page_index = owner_page_index + offset
        if page_index >= len(middle_pages):
            break
        page = middle_pages[page_index]
        continuation_lines = lines[reset_index:]
        line_bbox = [
            min(line["bbox"][0] for line in continuation_lines),
            min(line["bbox"][1] for line in continuation_lines),
            max(line["bbox"][2] for line in continuation_lines),
            max(line["bbox"][3] for line in continuation_lines),
        ]
        deleted = [
            block
            for block in page["para_blocks"]
            if block.get("lines_deleted")
        ]
        anchor = min(
            deleted,
            key=lambda block: sum(
                abs(left - right) for left, right in zip(block["bbox"], line_bbox)
            ),
            default=None,
        )
        raw_bbox = anchor["bbox"] if anchor else line_bbox
        normalized = _normalized_bbox(raw_bbox, page["page_size"])
        matching_source = min(
            normalized_pages[page_index],
            key=lambda block: sum(
                abs(left - right)
                for left, right in zip(block["bbox"], normalized)
            ),
            default=None,
        )
        if matching_source is not None:
            normalized = list(matching_source["bbox"])
        segments.append(
            {
                "pageIndex": page_index,
                "bbox": normalized,
            }
        )

    return segments


def _block_type(source: dict[str, Any]) -> str:
    source_type = source["type"]
    if source_type == "text":
        return "title" if source.get("text_level") is not None else "paragraph"
    return {
        "aside_text": "page_aside_text",
        "header": "page_header",
        "footer": "page_footer",
        "page_footnote": "footnote",
    }.get(source_type, source_type)


def _block_text(source: dict[str, Any]) -> str:
    if source["type"] != "table":
        return str(source.get("text", ""))

    parts: list[str] = []
    for field in ("table_caption", "table_body", "table_footnote"):
        value = source.get(field)
        values = value if isinstance(value, list) else [value]
        parts.extend(str(item).strip() for item in values if str(item or "").strip())
    return "\n".join(parts)


def normalize_result(result: MinerUResult) -> dict[str, Any]:
    middle = result.middle_json
    middle_pages = middle["pdf_info"]
    source_pages: list[list[dict[str, Any]]] = [[] for _ in middle_pages]
    for source in result.content_list:
        bbox = source.get("bbox")
        if (
            not isinstance(bbox, list)
            or len(bbox) != 4
            or not all(isinstance(value, (int, float)) for value in bbox)
        ):
            raise ValueError("MinerU block bbox must contain four numbers")
        page_index = source["page_idx"]
        if not 0 <= page_index < len(source_pages):
            raise ValueError("MinerU block page index is out of range")
        source_pages[page_index].append(source)

    pages: list[dict[str, Any]] = []
    for page_index, source_blocks in enumerate(source_pages):
        middle_page = middle_pages[page_index]
        blocks: list[dict[str, Any]] = []
        for block_index, source in enumerate(source_blocks):
            block_type = _block_type(source)
            role = "discarded" if block_type.startswith("page_") else "content"
            text = _block_text(source)
            normalized_bbox = list(source["bbox"])
            middle_block = _find_middle_block(middle_page, normalized_bbox)
            segments = [{"pageIndex": page_index, "bbox": normalized_bbox}]
            segments.extend(
                _continuation_segments(
                    middle_pages, source_pages, page_index, middle_block
                )
            )
            block: dict[str, Any] = {
                "blockId": f"p{page_index:04d}-b{block_index:04d}",
                "type": block_type,
                "role": role,
                "text": text,
                "editable": role == "content" and bool(text.strip()),
                "segments": segments,
            }
            if source.get("text_level") is not None:
                block["level"] = source["text_level"]
            blocks.append(block)
        pages.append(
            {
                "pageIndex": page_index,
                "sourceSize": middle_page["page_size"],
                "blocks": blocks,
            }
        )

    return {
        "schemaVersion": 1,
        "revision": 1,
        "model": {
            "backend": middle.get("_backend"),
            "version": middle.get("_version_name"),
            "effort": middle.get("_effort"),
            "ocrEnabled": middle.get("_ocr_enable"),
        },
        "coordinateSpace": {"width": 1000, "height": 1000},
        "pages": pages,
    }


def normalize_fixture(fixture_dir: Path) -> dict[str, Any]:
    markdown_path = next(fixture_dir.glob("*.md"))
    content_list_path = next(fixture_dir.glob("*_content_list.json"))
    v2_path = next(fixture_dir.glob("*_content_list_v2.json"), None)
    middle_path = next(fixture_dir.glob("*_middle.json"))
    return normalize_result(
        MinerUResult(
            md_content=markdown_path.read_text(encoding="utf-8"),
            middle_json=_load_json(middle_path),
            content_list=_load_json(content_list_path),
            content_list_v2=_load_json(v2_path) if v2_path else None,
        )
    )


async def import_extraction_result(
    session: AsyncSession,
    document: Document,
    job: ProcessingJob,
    result: MinerUResult,
    storage_root: Path,
) -> None:
    existing = await session.scalar(
        select(func.count(DocumentBlock.id)).where(
            DocumentBlock.document_id == document.id,
            DocumentBlock.source_job_id == job.id,
        )
    )
    if existing:
        return

    normalized = normalize_result(result)
    document_dir_key = Path(document.storage_key).parents[1].as_posix()
    result_dir = stored_path(
        storage_root,
        f"{document_dir_key}/extraction/{job.id}",
    )
    temporary = result_dir.with_name(f".{job.id}.importing")
    shutil.rmtree(temporary, ignore_errors=True)
    temporary.mkdir(parents=True)
    try:
        (temporary / "source.md").write_text(result.md_content, encoding="utf-8")
        (temporary / "middle.json").write_text(
            json.dumps(result.middle_json, ensure_ascii=False), encoding="utf-8"
        )
        (temporary / "content_list.json").write_text(
            json.dumps(result.content_list, ensure_ascii=False), encoding="utf-8"
        )
        if result.content_list_v2 is not None:
            (temporary / "content_list_v2.json").write_text(
                json.dumps(result.content_list_v2, ensure_ascii=False), encoding="utf-8"
            )
        if result_dir.exists():
            shutil.rmtree(result_dir)
        os.replace(temporary, result_dir)

        sort_order = 0
        for page in normalized["pages"]:
            for source in page["blocks"]:
                block = DocumentBlock(
                    document_id=document.id,
                    source_job_id=job.id,
                    block_key=source["blockId"],
                    sort_order=sort_order,
                    anchor_page_index=page["pageIndex"],
                    block_type=source["type"],
                    role=source["role"],
                    original_text=source["text"],
                    current_text=source["text"],
                    editable=source["editable"],
                    level=source.get("level"),
                )
                session.add(block)
                await session.flush()
                for fragment_index, segment in enumerate(source["segments"]):
                    session.add(
                        BlockFragment(
                            document_block_id=block.id,
                            page_index=segment["pageIndex"],
                            fragment_index=fragment_index,
                            bbox=segment["bbox"],
                        )
                    )
                sort_order += 1

        document.page_count = len(normalized["pages"])
        document.status = (
            "review_required"
            if document.processing_mode == "review_first"
            else "extracted"
        )
        job.status = "completed"
        job.progress = 100
        job.completed_at = datetime.now(UTC)
        await session.flush()
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        shutil.rmtree(result_dir, ignore_errors=True)
        raise
