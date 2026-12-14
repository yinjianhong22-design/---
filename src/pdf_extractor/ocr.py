"""Remote HTTP OCR client and PDF-to-image rendering helpers."""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import pymupdf

from pdf_extractor.config import Settings

_MAX_IMAGE_PIXELS = 20_000_000
_MAX_IMAGE_BYTES = int(11.5 * 1024 * 1024)


class InvalidPdfError(ValueError):
    """Raised when input bytes are empty, missing PDF header, or unreadable."""


class RemoteOcrError(RuntimeError):
    """Raised when the remote OCR service returns an error or invalid payload."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _extract_error_detail(response: httpx.Response) -> str:
    """Extract a concise error detail from an HTTP error response."""
    try:
        payload = response.json()
    except ValueError:
        return response.text.strip() or response.reason_phrase
    if isinstance(payload, dict) and payload.get("detail"):
        return str(payload["detail"])
    return response.text.strip() or response.reason_phrase


def _render_page_image(page: pymupdf.Page, dpi: int) -> tuple[bytes, str, str]:
    """Render a PyMuPDF page within remote pixel and byte limits."""
    scale = dpi / 72.0
    est_w = page.rect.width * scale
    est_h = page.rect.height * scale
    est_pixels = est_w * est_h
    if est_pixels > _MAX_IMAGE_PIXELS and est_pixels > 0:
        scale *= math.sqrt(_MAX_IMAGE_PIXELS / est_pixels)

    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB)
    img_bytes = pix.tobytes("png")
    if len(img_bytes) > _MAX_IMAGE_BYTES:
        img_bytes = pix.tobytes("jpeg", jpg_quality=90)
        return img_bytes, "jpg", "image/jpeg"
    return img_bytes, "png", "image/png"


class RemoteOcrClient:
    """Client for the remote FastAPI GPU/CPU OCR service."""

    def __init__(
        self,
        base_url: str = "http://192.168.51.50:8780",
        model: str = "paddle-v6-medium-gpu",
        dpi: int = 200,
        timeout: float = 300.0,
        http_client: httpx.Client | None = None,
        max_429_retries: int = 3,
        retry_backoff_seconds: float = 2.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.dpi = dpi
        self.timeout = timeout
        self.max_429_retries = max_429_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout, trust_env=False)

    def close(self) -> None:
        """Close the underlying httpx.Client if owned by this instance."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> RemoteOcrClient:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def check_health(self) -> bool:
        """Check whether the remote OCR service is reachable and exposes the configured model."""
        try:
            response = self._client.get(
                f"{self.base_url}/api/models",
                timeout=min(self.timeout, 5.0),
            )
            if response.status_code != 200:
                return False
            models = response.json()
        except (httpx.HTTPError, ValueError):
            return False

        if not isinstance(models, list):
            return False
        return any(isinstance(item, dict) and item.get("id") == self.model for item in models)

    def ocr_image(
        self,
        image_bytes: bytes,
        filename: str = "page.png",
        media_type: str = "image/png",
    ) -> str:
        """Submit a single rendered page image to /api/ocr and return its Markdown."""
        response: httpx.Response | None = None
        for attempt in range(self.max_429_retries + 1):
            try:
                response = self._client.post(
                    f"{self.base_url}/api/ocr",
                    files={"file": (filename, image_bytes, media_type)},
                    data={"models": self.model},
                )
            except httpx.TimeoutException as exc:
                raise RemoteOcrError(
                    f"Remote OCR timed out after {self.timeout}s.",
                    status_code=504,
                ) from exc
            except httpx.HTTPError as exc:
                raise RemoteOcrError(
                    f"Remote OCR request failed: {exc}",
                    status_code=502,
                ) from exc

            if response.status_code == 429 and attempt < self.max_429_retries:
                if self.retry_backoff_seconds > 0:
                    time.sleep(self.retry_backoff_seconds * (attempt + 1))
                continue
            break

        assert response is not None
        if response.status_code >= 400:
            detail = _extract_error_detail(response)
            raise RemoteOcrError(
                f"Remote OCR error ({response.status_code}): {detail}",
                status_code=response.status_code,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise RemoteOcrError(
                f"Remote OCR returned invalid JSON: {exc}",
                status_code=502,
            ) from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list) or not payload["results"]:
            raise RemoteOcrError("Remote OCR response missing 'results' list.", status_code=502)

        results = payload["results"]
        entry = next(
            (item for item in results if isinstance(item, dict) and item.get("engine") == self.model),
            results[0],
        )
        if not isinstance(entry, dict):
            raise RemoteOcrError("Remote OCR returned malformed result item.", status_code=502)
        if entry.get("error"):
            raise RemoteOcrError(
                f"Remote OCR model '{self.model}' failed: {entry['error']}",
                status_code=502,
            )

        return str(entry.get("markdown") or "").strip()

    def ocr_pdf(self, pdf_bytes: bytes, filename: str = "document.pdf") -> str:
        """Render PDF pages locally and recognize each page via the remote OCR service."""
        if not pdf_bytes or not pdf_bytes.startswith(b"%PDF-"):
            raise InvalidPdfError("Invalid PDF file: missing %PDF- header.")

        try:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        except Exception as exc:
            raise InvalidPdfError(f"Invalid PDF file: {exc}") from exc

        sections: list[str] = []
        with doc:
            for page_index, page in enumerate(doc, start=1):
                img_bytes, ext, media_type = _render_page_image(page, dpi=self.dpi)
                page_md = self.ocr_image(
                    img_bytes,
                    filename=f"page_{page_index}.{ext}",
                    media_type=media_type,
                )
                sections.append(f"## 第 {page_index} 页\n\n{page_md}".rstrip())

        return "\n\n".join(sections) + ("\n" if sections else "")


def pdf_bytes_to_markdown(
    pdf_bytes: bytes,
    settings: Settings | None = None,
    filename: str = "document.pdf",
    ocr_client: Any | None = None,
) -> str:
    """Convert in-memory PDF bytes to Markdown via the remote OCR service."""
    if ocr_client is not None:
        return ocr_client.ocr_pdf(pdf_bytes, filename=filename)

    cfg = settings or Settings()
    with RemoteOcrClient(
        base_url=cfg.ocr_base_url,
        model=cfg.ocr_model,
        dpi=cfg.ocr_dpi,
        timeout=cfg.ocr_timeout,
    ) as client:
        return client.ocr_pdf(pdf_bytes, filename=filename)


def pdf_to_markdown(
    pdf_path: Path,
    settings: Settings | None = None,
    ocr_client: Any | None = None,
) -> str:
    """Convert a PDF file to Markdown via the remote OCR service."""
    return pdf_bytes_to_markdown(
        pdf_path.read_bytes(),
        settings=settings,
        filename=pdf_path.name,
        ocr_client=ocr_client,
    )


def save_markdown(markdown: str, output_path: Path) -> Path:
    """Write Markdown content to disk using UTF-8 encoding."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown, encoding="utf-8")
    return output_path


def combine_documents_markdown(documents: Sequence[tuple[str, str]]) -> str:
    """Combine multiple (source_address, markdown) pairs with source headers."""
    sections: list[str] = []
    for source, markdown in documents:
        body = markdown.strip()
        if body:
            sections.append(f"# 文档来源：{source}\n\n{body}")
        else:
            sections.append(f"# 文档来源：{source}")
    return "\n\n".join(sections) + ("\n" if sections else "")
