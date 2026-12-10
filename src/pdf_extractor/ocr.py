"""PDF rendering and RapidOCR text extraction to Markdown."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf


def _extract_lines(ocr_output: Any) -> list[str]:
    """Extract ordered text lines from RapidOCR output (supports v1 tuple & v2/v3 objects)."""
    if ocr_output is None:
        return []

    if hasattr(ocr_output, "txts"):
        txts = getattr(ocr_output, "txts") or []
        return [str(item).strip() for item in txts if item is not None and str(item).strip()]

    items = ocr_output[0] if isinstance(ocr_output, tuple) and ocr_output else ocr_output
    if not items:
        return []

    lines: list[str] = []
    for entry in items:
        if isinstance(entry, str):
            text = entry.strip()
        elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
            second = entry[1]
            text = str(second[0]).strip() if isinstance(second, (list, tuple)) else str(second).strip()
        else:
            continue
        if text:
            lines.append(text)
    return lines


def _doc_to_markdown(
    doc: pymupdf.Document,
    dpi: int = 200,
    min_text_chars: int = 40,
    ocr_engine: Any | None = None,
) -> str:
    """Convert an open PyMuPDF document into page-segmented Markdown."""
    engine = ocr_engine
    sections: list[str] = []

    for page_index, page in enumerate(doc, start=1):
        native_text = page.get_text("text").strip()
        if len(native_text) >= min_text_chars:
            page_body = native_text
        else:
            if engine is None:
                from rapidocr import RapidOCR

                engine = RapidOCR()
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB)
            ocr_output = engine(pix.tobytes("png"))
            lines = _extract_lines(ocr_output)
            page_body = "\n".join(lines) if lines else native_text

        section = f"## 第 {page_index} 页\n\n{page_body}".rstrip()
        sections.append(section)

    return "\n\n".join(sections) + ("\n" if sections else "")


def pdf_to_markdown(
    pdf_path: Path,
    dpi: int = 200,
    min_text_chars: int = 40,
    ocr_engine: Any | None = None,
) -> str:
    """Convert a PDF file to page-segmented Markdown using PyMuPDF and RapidOCR."""
    with pymupdf.open(pdf_path) as doc:
        return _doc_to_markdown(doc, dpi=dpi, min_text_chars=min_text_chars, ocr_engine=ocr_engine)


def pdf_bytes_to_markdown(
    pdf_bytes: bytes,
    dpi: int = 200,
    min_text_chars: int = 40,
    ocr_engine: Any | None = None,
) -> str:
    """Convert in-memory PDF bytes to page-segmented Markdown without temporary files."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        return _doc_to_markdown(doc, dpi=dpi, min_text_chars=min_text_chars, ocr_engine=ocr_engine)


def save_markdown(markdown: str, output_path: Path) -> Path:
    """Write Markdown content to disk using UTF-8 encoding."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown, encoding="utf-8")
    return output_path
