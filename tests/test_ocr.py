import json

import httpx
import pymupdf
import pytest

from pdf_extractor.ocr import (
    InvalidPdfError,
    RemoteOcrClient,
    RemoteOcrError,
    combine_documents_markdown,
    pdf_to_markdown,
)


def _make_pdf_bytes(num_pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for _ in range(num_pages):
        doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def test_remote_ocr_client_renders_pdf_pages_and_submits_images():
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8", errors="ignore")
        page_num = len(captured) + 1
        captured.append(
            {
                "method": request.method,
                "path": request.url.path,
                "body": body,
            }
        )
        return httpx.Response(
            200,
            json={
                "filename": f"page_{page_num}.png",
                "results": [
                    {
                        "engine": "paddle-v6-medium-gpu",
                        "markdown": f"第{page_num}页正文",
                        "elapsed_seconds": 0.8,
                    }
                ],
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = RemoteOcrClient(
        base_url="http://192.168.51.50:8780",
        model="paddle-v6-medium-gpu",
        dpi=150,
        http_client=http_client,
    )

    md = client.ocr_pdf(_make_pdf_bytes(num_pages=2), filename="report.pdf")
    assert md == "## 第 1 页\n\n第1页正文\n\n## 第 2 页\n\n第2页正文\n"
    assert len(captured) == 2
    for idx, req in enumerate(captured, start=1):
        assert req["method"] == "POST"
        assert req["path"] == "/api/ocr"
        assert f'filename="page_{idx}.png"' in req["body"]
        assert "Content-Type: image/png" in req["body"]
        assert 'name="models"' in req["body"]
        assert "paddle-v6-medium-gpu" in req["body"]


def test_remote_ocr_client_retries_on_429_then_succeeds():
    attempts = {"count": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(429, json={"detail": "正在处理另一个文件，请稍后重试。"})
        return httpx.Response(
            200,
            json={
                "filename": "page_1.png",
                "results": [{"engine": "paddle-v6-medium-gpu", "markdown": "重试成功"}],
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = RemoteOcrClient(
        http_client=http_client,
        max_429_retries=2,
        retry_backoff_seconds=0.0,
    )

    md = client.ocr_pdf(_make_pdf_bytes(num_pages=1), filename="doc.pdf")
    assert attempts["count"] == 2
    assert md == "## 第 1 页\n\n重试成功\n"


def test_remote_ocr_client_validates_pdf_and_surfaces_errors(tmp_path):
    called = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        called["count"] += 1
        if called["count"] == 2:
            return httpx.Response(
                200,
                json={
                    "filename": "page_1.png",
                    "results": [{"engine": "paddle-v6-medium-gpu", "error": "识别超时。"}],
                },
            )
        return httpx.Response(413, json={"detail": "文件大小上限为 12 MiB。"})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = RemoteOcrClient(http_client=http_client)

    with pytest.raises(InvalidPdfError):
        client.ocr_pdf(b"not-a-pdf", filename="bad.pdf")
    with pytest.raises(InvalidPdfError):
        client.ocr_pdf(b"%PDF-1.4\ncorrupted-bytes", filename="corrupted.pdf")
    assert called["count"] == 0

    valid_pdf = _make_pdf_bytes(num_pages=1)
    with pytest.raises(RemoteOcrError) as err_413:
        client.ocr_pdf(valid_pdf, filename="big.pdf")
    assert err_413.value.status_code == 413
    assert "12 MiB" in str(err_413.value)

    pdf_path = tmp_path / "model_error.pdf"
    pdf_path.write_bytes(valid_pdf)
    with pytest.raises(RemoteOcrError) as err_model:
        pdf_to_markdown(pdf_path, ocr_client=client)
    assert err_model.value.status_code == 502
    assert "识别超时" in str(err_model.value)


def test_remote_ocr_client_check_health():
    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/models"
        return httpx.Response(
            200,
            content=json.dumps([{"id": "paddle-v6-medium-gpu", "label": "PP-OCRv6 Medium · 文字识别 GPU"}]),
            headers={"content-type": "application/json"},
        )

    ok_client = RemoteOcrClient(
        http_client=httpx.Client(transport=httpx.MockTransport(ok_handler)),
    )
    assert ok_client.check_health() is True

    missing_client = RemoteOcrClient(
        model="other-model",
        http_client=httpx.Client(transport=httpx.MockTransport(ok_handler)),
    )
    assert missing_client.check_health() is False

    def fail_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable")

    down_client = RemoteOcrClient(
        http_client=httpx.Client(transport=httpx.MockTransport(fail_handler)),
    )
    assert down_client.check_health() is False


def test_combine_documents_markdown_adds_source_headers():
    combined = combine_documents_markdown(
        [
            ("https://files.example.com/a.pdf", "## 第 1 页\n内容A\n"),
            ("https://files.example.com/b.pdf", ""),
        ]
    )
    assert "# 文档来源：https://files.example.com/a.pdf\n\n## 第 1 页\n内容A" in combined
    assert "# 文档来源：https://files.example.com/b.pdf" in combined
    assert combined.endswith("\n")
