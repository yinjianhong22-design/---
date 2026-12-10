"""FastAPI ASGI service exposing PDF OCR and template-driven extraction endpoints."""

from __future__ import annotations

import json
import threading
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from pdf_extractor.config import Settings, load_settings
from pdf_extractor.extractor import extract_fields_from_markdown
from pdf_extractor.ocr import pdf_bytes_to_markdown


class HealthResponse(BaseModel):
    """Health and readiness status of the service."""

    status: str
    ocr_ready: bool
    llm_base_url: str
    llm_model: str


class OcrResponse(BaseModel):
    """OCR result containing extracted Markdown text."""

    filename: str
    markdown: str


class ExtractResponse(BaseModel):
    """End-to-end extraction response with filled template data and warnings."""

    filename: str
    template_name: str
    markdown: str
    data: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class ExtractFromMarkdownRequest(BaseModel):
    """Request body for extracting fields directly from existing Markdown."""

    markdown: str
    template: dict[str, Any]


def _read_pdf_bytes(pdf: UploadFile, max_upload_mb: int) -> bytes:
    """Read uploaded PDF bytes and enforce non-empty and size limits."""
    data = pdf.file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
    limit_bytes = max_upload_mb * 1024 * 1024
    if len(data) > limit_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"PDF file exceeds {max_upload_mb} MB limit.",
        )
    return data


def _read_template_json(template_file: UploadFile) -> dict[str, Any]:
    """Read and validate uploaded JSON template."""
    raw = template_file.file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Uploaded template JSON file is empty.")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON template: {exc}") from exc

    if not isinstance(parsed, dict) or not isinstance(parsed.get("fields"), list):
        raise HTTPException(
            status_code=400,
            detail="Invalid template structure: expected an object with a 'fields' list.",
        )
    return parsed


def _run_ocr(request: Request, pdf_bytes: bytes) -> str:
    """Run PDF-to-Markdown conversion guarded by the OCR concurrency semaphore."""
    settings: Settings = request.app.state.settings
    semaphore: threading.BoundedSemaphore = request.app.state.ocr_semaphore
    engine = request.app.state.ocr_engine

    with semaphore:
        try:
            return pdf_bytes_to_markdown(
                pdf_bytes,
                dpi=settings.ocr_dpi,
                ocr_engine=engine,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid PDF file: {exc}") from exc


def create_app(
    settings: Settings | None = None,
    ocr_engine: Any | None = None,
    llm_client: Any | None = None,
    preload_ocr: bool = True,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    active_settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.settings = active_settings
        application.state.llm_client = llm_client
        application.state.ocr_semaphore = threading.BoundedSemaphore(
            active_settings.ocr_max_concurrency
        )
        if ocr_engine is not None:
            application.state.ocr_engine = ocr_engine
        elif preload_ocr:
            from rapidocr import RapidOCR

            application.state.ocr_engine = RapidOCR()
        else:
            application.state.ocr_engine = None

        yield
        application.state.ocr_engine = None

    application = FastAPI(
        title="PDF Extractor Service",
        version="0.1.0",
        description="PDF OCR to Markdown and template-driven semantic extraction API",
        lifespan=lifespan,
    )

    @application.get("/health", response_model=HealthResponse, tags=["System"])
    def health(request: Request) -> HealthResponse:
        cfg: Settings = request.app.state.settings
        return HealthResponse(
            status="ok",
            ocr_ready=request.app.state.ocr_engine is not None,
            llm_base_url=cfg.llm_base_url,
            llm_model=cfg.llm_model,
        )

    @application.post("/api/v1/ocr", response_model=OcrResponse, tags=["Extraction"])
    def ocr_pdf(request: Request, pdf: UploadFile = File(...)) -> OcrResponse:
        cfg: Settings = request.app.state.settings
        pdf_bytes = _read_pdf_bytes(pdf, cfg.max_upload_mb)
        markdown = _run_ocr(request, pdf_bytes)
        return OcrResponse(filename=pdf.filename or "", markdown=markdown)

    @application.post("/api/v1/extract", response_model=ExtractResponse, tags=["Extraction"])
    def extract_pdf(
        request: Request,
        pdf: UploadFile = File(...),
        template: UploadFile = File(...),
    ) -> ExtractResponse:
        cfg: Settings = request.app.state.settings
        pdf_bytes = _read_pdf_bytes(pdf, cfg.max_upload_mb)
        template_data = _read_template_json(template)
        markdown = _run_ocr(request, pdf_bytes)

        filled, warnings = extract_fields_from_markdown(
            markdown=markdown,
            template=template_data,
            settings=cfg,
            client=request.app.state.llm_client,
        )
        return ExtractResponse(
            filename=pdf.filename or "",
            template_name=str(template_data.get("title", "")),
            markdown=markdown,
            data=filled,
            warnings=warnings,
        )

    @application.post(
        "/api/v1/extract-from-markdown",
        response_model=ExtractResponse,
        tags=["Extraction"],
    )
    def extract_from_markdown(
        request: Request,
        payload: ExtractFromMarkdownRequest,
    ) -> ExtractResponse:
        if not isinstance(payload.template.get("fields"), list):
            raise HTTPException(
                status_code=400,
                detail="Invalid template structure: expected an object with a 'fields' list.",
            )
        cfg: Settings = request.app.state.settings
        filled, warnings = extract_fields_from_markdown(
            markdown=payload.markdown,
            template=payload.template,
            settings=cfg,
            client=request.app.state.llm_client,
        )
        return ExtractResponse(
            filename="",
            template_name=str(payload.template.get("title", "")),
            markdown=payload.markdown,
            data=filled,
            warnings=warnings,
        )

    return application


app = create_app()
