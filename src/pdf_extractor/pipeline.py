"""End-to-end single and batch extraction pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from pdf_extractor.config import Settings
from pdf_extractor.extractor import extract_fields_from_markdown
from pdf_extractor.ocr import pdf_to_markdown, save_markdown
from pdf_extractor.template import load_template


class RunResult(BaseModel):
    """Execution result for one PDF + template pair."""

    pdf_path: Path
    template_path: Path
    markdown_path: Path
    json_path: Path | None = None
    warnings: list[str] = Field(default_factory=list)


def run_single(
    pdf_path: Path,
    template_path: Path,
    output_dir: Path,
    settings: Settings,
    skip_ocr_if_exists: bool = False,
    ocr_only: bool = False,
    ocr_engine: Any | None = None,
    llm_client: Any | None = None,
) -> RunResult:
    """Run OCR (or reuse existing Markdown) and optionally extract fields to JSON."""
    markdown_path = output_dir / "markdown" / f"{pdf_path.stem}.md"

    if skip_ocr_if_exists and markdown_path.exists():
        markdown = markdown_path.read_text(encoding="utf-8")
    else:
        markdown = pdf_to_markdown(pdf_path, dpi=settings.ocr_dpi, ocr_engine=ocr_engine)
        save_markdown(markdown, markdown_path)

    if ocr_only:
        return RunResult(
            pdf_path=pdf_path,
            template_path=template_path,
            markdown_path=markdown_path,
        )

    template = load_template(template_path)
    filled, warnings = extract_fields_from_markdown(
        markdown=markdown,
        template=template,
        settings=settings,
        client=llm_client,
    )

    json_path = output_dir / "json" / f"{template_path.stem}.filled.json"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(filled, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return RunResult(
        pdf_path=pdf_path,
        template_path=template_path,
        markdown_path=markdown_path,
        json_path=json_path,
        warnings=warnings,
    )


def run_batch(
    manifest_path: Path,
    output_dir: Path,
    settings: Settings,
    skip_ocr_if_exists: bool = False,
    ocr_only: bool = False,
    ocr_engine: Any | None = None,
    llm_client: Any | None = None,
) -> list[RunResult]:
    """Run extraction across all entries defined in a JSON manifest."""
    entries = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError(f"Manifest must be a JSON list: {manifest_path}")

    base_dir = manifest_path.parent
    results: list[RunResult] = []
    for entry in entries:
        pdf_path = Path(entry["pdf"])
        if not pdf_path.is_absolute():
            pdf_path = base_dir / pdf_path

        template_path = Path(entry["template"])
        if not template_path.is_absolute():
            template_path = base_dir / template_path

        result = run_single(
            pdf_path=pdf_path,
            template_path=template_path,
            output_dir=output_dir,
            settings=settings,
            skip_ocr_if_exists=skip_ocr_if_exists,
            ocr_only=ocr_only,
            ocr_engine=ocr_engine,
            llm_client=llm_client,
        )
        results.append(result)
    return results
