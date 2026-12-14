"""FastAPI ASGI service exposing URL-based PDF OCR and template-driven extraction endpoints."""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from pdf_extractor.config import Settings, load_settings
from pdf_extractor.extractor import extract_fields_from_markdown
from pdf_extractor.fetcher import PdfFetcher, PdfFetchError, derive_filename
from pdf_extractor.ocr import (
    InvalidPdfError,
    RemoteOcrClient,
    RemoteOcrError,
    combine_documents_markdown,
    pdf_bytes_to_markdown,
)
from pdf_extractor.template import validate_template


class HealthResponse(BaseModel):
    """Health and readiness status of the service."""

    status: str
    ocr_ready: bool
    ocr_base_url: str
    ocr_model: str
    llm_base_url: str
    llm_model: str


class OcrUrlRequest(BaseModel):
    """Request body for running OCR on a remote PDF URL."""

    url: str = Field(..., min_length=1)
    filename: str | None = None


class OcrResponse(BaseModel):
    """OCR result containing extracted Markdown text."""

    url: str
    filename: str
    markdown: str


class DocumentInput(BaseModel):
    """Remote PDF input reference with optional display filename and DataSource address."""

    url: str = Field(..., min_length=1)
    source: str | None = None
    filename: str | None = None


class ExtractRequest(BaseModel):
    """Request body for extracting fields from one or more remote/shared PDF addresses."""

    documents: list[DocumentInput] = Field(..., min_length=1)
    template: str = Field(..., min_length=1)


class ExtractResponse(BaseModel):
    """End-to-end extraction response with filled template data and warnings."""

    filenames: list[str]
    sources: list[str] = Field(default_factory=list)
    template_name: str
    markdown: str
    data: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class ExtractFromMarkdownRequest(BaseModel):
    """Request body for extracting fields directly from existing Markdown."""

    markdown: str
    template: str = Field(..., min_length=1)


_REMOTE_OCR_STATUS_PASSTHROUGH = frozenset({400, 413, 415, 429, 502, 503, 504})


def _fetch_pdf(request: Request, url: str) -> bytes:
    """Download remote or shared-root PDF bytes using the configured PdfFetcher."""
    fetcher = request.app.state.pdf_fetcher
    try:
        return fetcher.fetch_pdf(url)
    except PdfFetchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _fetch_template(request: Request, template_ref: str) -> dict[str, Any]:
    """Fetch, decode, and validate a JSON template from a URL or PDF_LOCAL_ROOT path."""
    fetcher = request.app.state.pdf_fetcher
    try:
        parsed = fetcher.fetch_json(template_ref.strip())
    except PdfFetchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    try:
        return validate_template(parsed)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _run_ocr(request: Request, pdf_bytes: bytes, filename: str = "document.pdf") -> str:
    """Run PDF-to-Markdown conversion guarded by the OCR concurrency semaphore."""
    semaphore: threading.BoundedSemaphore = request.app.state.ocr_semaphore
    ocr_client = request.app.state.ocr_client

    with semaphore:
        try:
            return pdf_bytes_to_markdown(
                pdf_bytes,
                filename=filename,
                ocr_client=ocr_client,
            )
        except InvalidPdfError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RemoteOcrError as exc:
            status = exc.status_code if exc.status_code in _REMOTE_OCR_STATUS_PASSTHROUGH else 502
            raise HTTPException(status_code=status, detail=str(exc)) from exc


def create_app(
    settings: Settings | None = None,
    ocr_client: Any | None = None,
    llm_client: Any | None = None,
    pdf_fetcher: Any | None = None,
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
        owns_ocr_client = ocr_client is None
        if owns_ocr_client:
            application.state.ocr_client = RemoteOcrClient(
                base_url=active_settings.ocr_base_url,
                model=active_settings.ocr_model,
                dpi=active_settings.ocr_dpi,
                timeout=active_settings.ocr_timeout,
            )
        else:
            application.state.ocr_client = ocr_client

        owns_pdf_fetcher = pdf_fetcher is None
        if owns_pdf_fetcher:
            application.state.pdf_fetcher = PdfFetcher(
                max_size_mb=active_settings.pdf_max_size_mb,
                timeout=active_settings.pdf_fetch_timeout,
                allowed_hosts=active_settings.pdf_allowed_hosts,
                allow_private_network=active_settings.pdf_allow_private_network,
                local_root=active_settings.pdf_local_root,
            )
        else:
            application.state.pdf_fetcher = pdf_fetcher

        yield
        if owns_ocr_client and application.state.ocr_client is not None:
            application.state.ocr_client.close()
        if owns_pdf_fetcher and application.state.pdf_fetcher is not None:
            application.state.pdf_fetcher.close()
        application.state.ocr_client = None
        application.state.pdf_fetcher = None

    application = FastAPI(
        title="PDF Extractor Service",
        version="0.2.0",
        description="URL-based PDF OCR to Markdown and template-driven semantic extraction API",
        lifespan=lifespan,
    )

    @application.get("/health", response_model=HealthResponse, tags=["System"])
    def health(request: Request) -> HealthResponse:
        cfg: Settings = request.app.state.settings
        client = request.app.state.ocr_client
        return HealthResponse(
            status="ok",
            ocr_ready=bool(client and client.check_health()),
            ocr_base_url=cfg.ocr_base_url,
            ocr_model=cfg.ocr_model,
            llm_base_url=cfg.llm_base_url,
            llm_model=cfg.llm_model,
        )

    @application.post("/api/v1/ocr", response_model=OcrResponse, tags=["Extraction"])
    def ocr_pdf(request: Request, payload: OcrUrlRequest) -> OcrResponse:
        url = payload.url.strip()
        filename = (payload.filename or "").strip() or derive_filename(url, "document.pdf")
        pdf_bytes = _fetch_pdf(request, url)
        markdown = _run_ocr(request, pdf_bytes, filename=filename)
        return OcrResponse(url=url, filename=filename, markdown=markdown)

    @application.post("/api/v1/extract", response_model=ExtractResponse, tags=["Extraction"])
    def extract_pdf(request: Request, payload: ExtractRequest) -> ExtractResponse:
        template_data = _fetch_template(request, payload.template)

        cfg: Settings = request.app.state.settings
        filenames: list[str] = []
        resolved_sources: list[str] = []
        doc_markdowns: list[tuple[str, str]] = []

        for idx, doc in enumerate(payload.documents, start=1):
            url = doc.url.strip()
            src = (doc.source or "").strip() or url
            filename = (doc.filename or "").strip() or derive_filename(
                url, f"document_{idx}.pdf"
            )
            pdf_bytes = _fetch_pdf(request, url)
            md = _run_ocr(request, pdf_bytes, filename=filename)
            filenames.append(filename)
            resolved_sources.append(src)
            doc_markdowns.append((src, md))

        markdown = combine_documents_markdown(doc_markdowns)
        filled, warnings = extract_fields_from_markdown(
            markdown=markdown,
            template=template_data,
            settings=cfg,
            client=request.app.state.llm_client,
            allowed_sources=resolved_sources,
        )
        return ExtractResponse(
            filenames=filenames,
            sources=resolved_sources,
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
        template_data = _fetch_template(request, payload.template)
        cfg: Settings = request.app.state.settings
        filled, warnings = extract_fields_from_markdown(
            markdown=payload.markdown,
            template=template_data,
            settings=cfg,
            client=request.app.state.llm_client,
        )
        return ExtractResponse(
            filenames=[],
            sources=[],
            template_name=str(template_data.get("title", "")),
            markdown=payload.markdown,
            data=filled,
            warnings=warnings,
        )

    return application


app = create_app()
