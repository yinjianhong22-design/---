"""End-to-end single and batch extraction pipeline."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from pdf_extractor.config import Settings
from pdf_extractor.extractor import extract_fields_from_markdown
from pdf_extractor.ocr import (
    RemoteOcrClient,
    combine_documents_markdown,
    pdf_to_markdown,
    save_markdown,
)
from pdf_extractor.template import load_template


class RunResult(BaseModel):
    """Execution result for one multi-PDF + template extraction task."""

    pdf_paths: list[Path]
    sources: list[str] = Field(default_factory=list)
    template_path: Path
    markdown_paths: list[Path]
    json_path: Path | None = None
    warnings: list[str] = Field(default_factory=list)


def run_single(
    pdf_paths: Sequence[Path],
    template_path: Path,
    output_dir: Path,
    settings: Settings,
    sources: Sequence[str] | None = None,
    skip_ocr_if_exists: bool = False,
    ocr_only: bool = False,
    ocr_client: Any | None = None,
    llm_client: Any | None = None,
) -> RunResult:
    """Run OCR (or reuse existing Markdown) across one or more PDFs and extract fields to JSON."""
    paths = list(pdf_paths)
    if not paths:
        raise ValueError("At least one PDF path is required.")

    if sources is None:
        resolved_sources = [str(p) for p in paths]
    else:
        if len(sources) != len(paths):
            raise ValueError("Number of sources must match number of pdf_paths.")
        resolved_sources = [str(src).strip() or str(p) for src, p in zip(sources, paths)]

    markdown_paths: list[Path] = []
    doc_markdowns: list[tuple[str, str]] = []
    for pdf_path, src in zip(paths, resolved_sources):
        markdown_path = output_dir / "markdown" / f"{pdf_path.stem}.md"
        if skip_ocr_if_exists and markdown_path.exists():
            md = markdown_path.read_text(encoding="utf-8")
        else:
            md = pdf_to_markdown(pdf_path, settings=settings, ocr_client=ocr_client)
            save_markdown(md, markdown_path)
        markdown_paths.append(markdown_path)
        doc_markdowns.append((src, md))

    if ocr_only:
        return RunResult(
            pdf_paths=paths,
            sources=resolved_sources,
            template_path=template_path,
            markdown_paths=markdown_paths,
        )

    markdown = combine_documents_markdown(doc_markdowns)
    template = load_template(template_path)
    filled, warnings = extract_fields_from_markdown(
        markdown=markdown,
        template=template,
        settings=settings,
        client=llm_client,
        allowed_sources=resolved_sources,
    )

    json_path = output_dir / "json" / f"{template_path.stem}.filled.json"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(filled, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return RunResult(
        pdf_paths=paths,
        sources=resolved_sources,
        template_path=template_path,
        markdown_paths=markdown_paths,
        json_path=json_path,
        warnings=warnings,
    )


def run_batch(
    manifest_path: Path,
    output_dir: Path,
    settings: Settings,
    skip_ocr_if_exists: bool = False,
    ocr_only: bool = False,
    ocr_client: Any | None = None,
    llm_client: Any | None = None,
) -> list[RunResult]:
    """Run extraction across all entries defined in a JSON manifest."""
    entries = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError(f"Manifest must be a JSON list: {manifest_path}")

    base_dir = manifest_path.parent
    owns_ocr_client = ocr_client is None
    active_ocr_client = (
        RemoteOcrClient(
            base_url=settings.ocr_base_url,
            model=settings.ocr_model,
            dpi=settings.ocr_dpi,
            timeout=settings.ocr_timeout,
        )
        if owns_ocr_client
        else ocr_client
    )

    results: list[RunResult] = []
    try:
        for entry in entries:
            raw_pdfs = entry.get("pdfs")
            if not isinstance(raw_pdfs, list) or not raw_pdfs:
                raise ValueError(f"Manifest entry must specify a non-empty 'pdfs' list: {entry}")

            pdf_paths: list[Path] = []
            for raw_pdf in raw_pdfs:
                p = Path(raw_pdf)
                if not p.is_absolute():
                    p = base_dir / p
                pdf_paths.append(p)

            raw_sources = entry.get("sources")
            if raw_sources is not None and not isinstance(raw_sources, list):
                raise ValueError(f"Manifest entry 'sources' must be a list when provided: {entry}")

            template_path = Path(entry["template"])
            if not template_path.is_absolute():
                template_path = base_dir / template_path

            result = run_single(
                pdf_paths=pdf_paths,
                template_path=template_path,
                output_dir=output_dir,
                settings=settings,
                sources=[str(s) for s in raw_sources] if raw_sources is not None else None,
                skip_ocr_if_exists=skip_ocr_if_exists,
                ocr_only=ocr_only,
                ocr_client=active_ocr_client,
                llm_client=llm_client,
            )
            results.append(result)
    finally:
        if owns_ocr_client and active_ocr_client is not None:
            active_ocr_client.close()
    return results
