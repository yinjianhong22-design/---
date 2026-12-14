"""Command-line interface for pdf-extractor."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

from pdf_extractor.config import load_settings
from pdf_extractor.pipeline import run_batch, run_single


def _add_common_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output", type=Path, default=Path("output"), help="Output directory")
    parser.add_argument("--skip-ocr", action="store_true", help="Reuse existing Markdown if present")
    parser.add_argument("--ocr-only", action="store_true", help="Only run OCR to Markdown")
    parser.add_argument("--env", type=Path, default=None, help="Optional .env file path")


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(prog="pdf-extractor", description="PDF OCR and template extraction CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    single_parser = subparsers.add_parser("single", help="Process one or more PDFs against a template")
    single_parser.add_argument("--pdfs", nargs="+", type=Path, required=True, help="Input PDF path(s)")
    single_parser.add_argument(
        "--sources",
        nargs="+",
        type=str,
        default=None,
        help="Optional source address(es) aligned with --pdfs",
    )
    single_parser.add_argument("--template", type=Path, required=True, help="Input JSON template path")
    _add_common_flags(single_parser)

    batch_parser = subparsers.add_parser("batch", help="Process tasks from a JSON manifest")
    batch_parser.add_argument("--manifest", type=Path, default=Path("tasks.json"), help="Manifest JSON path")
    _add_common_flags(batch_parser)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = load_settings(args.env)

    if args.command == "single":
        results = [
            run_single(
                pdf_paths=args.pdfs,
                template_path=args.template,
                output_dir=args.output,
                settings=settings,
                sources=args.sources,
                skip_ocr_if_exists=args.skip_ocr,
                ocr_only=args.ocr_only,
            )
        ]
    else:
        results = run_batch(
            manifest_path=args.manifest,
            output_dir=args.output,
            settings=settings,
            skip_ocr_if_exists=args.skip_ocr,
            ocr_only=args.ocr_only,
        )

    for res in results:
        pdf_names = ", ".join(p.name for p in res.pdf_paths)
        md_paths = ", ".join(str(p) for p in res.markdown_paths)
        print(f"[OK] PDFs=[{pdf_names}] -> MDs=[{md_paths}]")
        if res.json_path is not None:
            print(f"     JSON={res.json_path}")
        for warn in res.warnings:
            print(f"     [WARN] {warn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
