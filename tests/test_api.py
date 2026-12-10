import json
from types import SimpleNamespace

import pymupdf
from fastapi.testclient import TestClient

from pdf_extractor.api import create_app
from pdf_extractor.config import Settings


def _make_pdf_bytes(native_text: str | None = None) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    if native_text:
        page.insert_text((72, 72), native_text)
    data = doc.tobytes()
    doc.close()
    return data


def _fake_llm_client(payload: str):
    return SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **_: SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]
                )
            )
        )
    )


def _sample_template() -> dict:
    return {
        "title": "工可立项批复",
        "fields": [
            {
                "key": "K039",
                "label": "办理情况",
                "type": "select",
                "value": "",
                "options": [
                    {"label": "已批复", "value": "已批复"},
                    {"label": "未批复", "value": "未批复"},
                ],
            },
            {
                "key": "K043A",
                "label": "里程长度（公里）",
                "type": "number",
                "value": None,
            },
        ],
    }


def test_health_reports_ready_with_injected_ocr_engine():
    app = create_app(
        settings=Settings(llm_model="qwen2.5:7b"),
        ocr_engine=lambda _b: SimpleNamespace(txts=["ok"]),
        llm_client=_fake_llm_client("{}"),
    )
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["ocr_ready"] is True
    assert body["llm_model"] == "qwen2.5:7b"


def test_ocr_endpoint_processes_pdf_and_rejects_invalid_pdf():
    app = create_app(
        ocr_engine=lambda _b: SimpleNamespace(txts=["OCR 识别内容"]),
        llm_client=_fake_llm_client("{}"),
    )
    with TestClient(app) as client:
        ok_resp = client.post(
            "/api/v1/ocr",
            files={"pdf": ("blank.pdf", _make_pdf_bytes(), "application/pdf")},
        )
        assert ok_resp.status_code == 200
        assert "OCR 识别内容" in ok_resp.json()["markdown"]

        bad_resp = client.post(
            "/api/v1/ocr",
            files={"pdf": ("bad.pdf", b"not-a-pdf", "application/pdf")},
        )
        assert bad_resp.status_code == 400


def test_extract_endpoint_fills_template_and_validates_inputs():
    app = create_app(
        settings=Settings(max_upload_mb=1),
        ocr_engine=lambda _b: SimpleNamespace(txts=["同意批复，全长58.7公里"]),
        llm_client=_fake_llm_client('{"K039": "无效选项", "K043A": "58.7"}'),
    )
    tpl_bytes = json.dumps(_sample_template(), ensure_ascii=False).encode("utf-8")

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/extract",
            files={
                "pdf": ("test.pdf", _make_pdf_bytes(), "application/pdf"),
                "template": ("tpl.json", tpl_bytes, "application/json"),
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["template_name"] == "工可立项批复"
        assert data["data"]["fields"][0]["value"] == ""
        assert data["data"]["fields"][1]["value"] == 58.7
        assert len(data["warnings"]) == 1

        bad_tpl = client.post(
            "/api/v1/extract",
            files={
                "pdf": ("test.pdf", _make_pdf_bytes(), "application/pdf"),
                "template": ("bad.json", b"{invalid", "application/json"),
            },
        )
        assert bad_tpl.status_code == 400

        too_large = client.post(
            "/api/v1/extract",
            files={
                "pdf": ("big.pdf", b"0" * (1024 * 1024 + 10), "application/pdf"),
                "template": ("tpl.json", tpl_bytes, "application/json"),
            },
        )
        assert too_large.status_code == 413


def test_extract_from_markdown_endpoint():
    app = create_app(
        ocr_engine=lambda _b: SimpleNamespace(txts=[]),
        llm_client=_fake_llm_client('{"K039": "已批复", "K043A": 63.52}'),
    )
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/extract-from-markdown",
            json={
                "markdown": "## 第 1 页\n同意批复，全长63.52公里。",
                "template": _sample_template(),
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"]["fields"][0]["value"] == "已批复"
    assert body["data"]["fields"][1]["value"] == 63.52
    assert body["warnings"] == []
