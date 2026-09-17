import re
from collections.abc import Iterable
from html import unescape
from typing import Any


def _plain_html(value: str) -> str:
    return unescape(
        re.sub(
            r"<[^>]+>",
            "",
            re.sub(r"<br\s*/?>", "\n", value, flags=re.IGNORECASE),
        )
    ).strip()


def _markdown_table(value: str) -> str:
    table = re.search(
        r"<table\b[^>]*>[\s\S]*?</table>", value, flags=re.IGNORECASE
    )
    if table is None:
        return value
    rows = [
        [
            _plain_html(cell).replace("|", r"\|")
            for cell in re.findall(
                r"<t[dh]\b[^>]*>([\s\S]*?)</t[dh]>",
                row,
                flags=re.IGNORECASE,
            )
        ]
        for row in re.findall(
            r"<tr\b[^>]*>([\s\S]*?)</tr>",
            table.group(),
            flags=re.IGNORECASE,
        )
    ]
    rows = [row for row in rows if row]
    if not rows:
        return value
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    markdown = [
        "| " + " | ".join(rows[0]) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
        *("| " + " | ".join(row) + " |" for row in rows[1:]),
    ]
    before = _plain_html(value[: table.start()])
    after = _plain_html(value[table.end() :])
    return "\n\n".join(part for part in [before, "\n".join(markdown), after] if part)


def build_markdown(
    blocks: Iterable[Any],
    include_headers_footers: bool = False,
) -> str:
    parts: list[str] = []
    for block in blocks:
        text = block.current_text.strip()
        is_header_or_footer = block.block_type in {"page_header", "page_footer"}
        if (
            not text
            or block.role != "content"
            and not (include_headers_footers and is_header_or_footer)
        ):
            continue
        if block.block_type == "title":
            level = min(max(block.level or 1, 1), 4)
            text = f"{'#' * level} {text}"
        elif block.block_type == "table":
            text = _markdown_table(text)
        parts.append(text)
    return "\n\n".join(parts).rstrip() + "\n" if parts else ""
