"""Split long documents into page-based chunks for LLM extraction."""

from __future__ import annotations

import re

PAGE_MARKER = re.compile(r"--- Page \d+ ---")


def chunk_document_text(full_text: str, max_chars: int) -> list[str]:
    """Group pages into chunks that fit within max_chars."""
    if len(full_text) <= max_chars:
        return [full_text]

    pages = PAGE_MARKER.split(full_text)
    markers = PAGE_MARKER.findall(full_text)

    if not markers:
        # No page markers — hard split by character count.
        chunks: list[str] = []
        for i in range(0, len(full_text), max_chars):
            chunks.append(full_text[i : i + max_chars])
        return chunks

    # Reconstruct page blocks with their headers.
    blocks: list[str] = []
    for i, body in enumerate(pages):
        if i == 0 and body.strip():
            blocks.append(body.strip())
            continue
        if i > 0 and i - 1 < len(markers):
            blocks.append(f"{markers[i - 1]}\n{body.strip()}".strip())

    chunks = []
    current: list[str] = []
    current_len = 0

    for block in blocks:
        block_len = len(block) + 2
        if current and current_len + block_len > max_chars:
            chunks.append("\n\n".join(current))
            current = [block]
            current_len = block_len
        else:
            current.append(block)
            current_len += block_len

    if current:
        chunks.append("\n\n".join(current))

    return chunks or [full_text]
