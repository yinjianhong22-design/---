import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from pdf_extractor.api import create_app
from pdf_extractor.config import Settings
from pdf_extractor.fetcher import PdfFetchError
from pdf_extractor.ocr import InvalidPdfError, RemoteOcrError


def _make_pdf_bytes() -> bytes:
    return b"%PDF-1.4\n%%EOF\n"


class _FakeOcrClient:
    def __init__(self, handler=None, *, healthy: bool = True) -> None:
        self._handler = handler
        self._healthy = healthy

    def check_health(self) -> bool:
        return self._healthy

    def ocr_pdf(self, pdf_bytes: bytes, filename: str = "document.pdf") -> str:
        if not pdf_bytes or not pdf_bytes.startswith(b"%PDF-"):
            raise InvalidPdfError("Invalid PDF file: missing %PDF- header.")
        if self._handler is None:
            return ""
        return self._handler(pdf_bytes, filename)


class _FakePdfFetcher:
    def __init__(self, mapping: dict[str, bytes | dict | Exception] | None = None) -> None:
        self._mapping = mapping or {}
        self.requested_pdf_urls: list[str] = []
        self.requested_template_urls: list[str] = []

    def fetch_pdf(self, url: str) -> bytes:
        self.requested_pdf_urls.append(url)
        item = self._mapping.get(url)
        if item is None:
            raise PdfFetchError(f"Missing stub for {url}", status_code=502)
        if isinstance(item, Exception):
            raise item
        if not isinstance(item, bytes):
            raise AssertionError(f"Expected bytes stub for PDF {url!r}")
        return item

    def fetch_json(self, url: str):
        self.requested_template_urls.append(url)
        item = self._mapping.get(url)
        if item is None:
            raise PdfFetchError(f"Missing stub for {url}", status_code=404)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, bytes):
            try:
                return json.loads(item.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PdfFetchError(f"Invalid JSON template: {exc}", status_code=400) from exc
        return item

    def close(self) -> None:
        return None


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
                    "已批复",
                    "未批复",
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


def test_health_reports_ready_with_injected_ocr_client():
    app = create_app(
        settings=Settings(
            llm_model="qwen2.5:7b",
            ocr_base_url="http://192.168.51.50:8780",
            ocr_model="paddle-v6-medium-gpu",
        ),
        ocr_client=_FakeOcrClient(lambda _b, _f: "ok\n", healthy=True),
        llm_client=_fake_llm_client("{}"),
        pdf_fetcher=_FakePdfFetcher(),
    )
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["ocr_ready"] is True
    assert body["ocr_base_url"] == "http://192.168.51.50:8780"
    assert body["ocr_model"] == "paddle-v6-medium-gpu"
    assert body["llm_model"] == "qwen2.5:7b"


def test_ocr_endpoint_fetches_url_and_maps_errors():
    fetcher = _FakePdfFetcher(
        {
            "https://files.example.com/docs/6.1%E5%B7%A5%E5%8F%AF.pdf": _make_pdf_bytes(),
            "https://files.example.com/bad.pdf": b"not-a-pdf",
            "https://files.example.com/too-big.pdf": PdfFetchError("PDF exceeds limit", status_code=413),
            "https://files.example.com/timeout.pdf": PdfFetchError("Timed out", status_code=504),
        }
    )
    app = create_app(
        ocr_client=_FakeOcrClient(lambda _b, fn: f"OCR 识别内容 ({fn})\n"),
        llm_client=_fake_llm_client("{}"),
        pdf_fetcher=fetcher,
    )
    with TestClient(app) as client:
        ok_resp = client.post(
            "/api/v1/ocr",
            json={"url": "https://files.example.com/docs/6.1%E5%B7%A5%E5%8F%AF.pdf"},
        )
        assert ok_resp.status_code == 200
        ok_body = ok_resp.json()
        assert ok_body["url"] == "https://files.example.com/docs/6.1%E5%B7%A5%E5%8F%AF.pdf"
        assert ok_body["filename"] == "6.1工可.pdf"
        assert "OCR 识别内容 (6.1工可.pdf)" in ok_body["markdown"]

        bad_pdf_resp = client.post(
            "/api/v1/ocr",
            json={"url": "https://files.example.com/bad.pdf"},
        )
        assert bad_pdf_resp.status_code == 400

        too_big_resp = client.post(
            "/api/v1/ocr",
            json={"url": "https://files.example.com/too-big.pdf"},
        )
        assert too_big_resp.status_code == 413

        timeout_resp = client.post(
            "/api/v1/ocr",
            json={"url": "https://files.example.com/timeout.pdf"},
        )
        assert timeout_resp.status_code == 504


def test_ocr_endpoint_propagates_remote_ocr_status_codes():
    fetcher = _FakePdfFetcher({"https://files.example.com/doc.pdf": _make_pdf_bytes()})

    def raise_413(_b: bytes, _fn: str) -> str:
        raise RemoteOcrError("Remote OCR error (413): 文件大小上限为 12 MiB。", status_code=413)

    app_413 = create_app(
        ocr_client=_FakeOcrClient(raise_413),
        llm_client=_fake_llm_client("{}"),
        pdf_fetcher=fetcher,
    )
    with TestClient(app_413) as client:
        resp_413 = client.post("/api/v1/ocr", json={"url": "https://files.example.com/doc.pdf"})
        assert resp_413.status_code == 413

    def raise_429(_b: bytes, _fn: str) -> str:
        raise RemoteOcrError("Remote OCR error (429): busy", status_code=429)

    app_429 = create_app(
        ocr_client=_FakeOcrClient(raise_429),
        llm_client=_fake_llm_client("{}"),
        pdf_fetcher=fetcher,
    )
    with TestClient(app_429) as client:
        resp_429 = client.post("/api/v1/ocr", json={"url": "https://files.example.com/doc.pdf"})
        assert resp_429.status_code == 429


def test_extract_endpoint_fetches_template_url_and_fails_fast():
    fetcher = _FakePdfFetcher(
        {
            "https://files.example.com/test.pdf": _make_pdf_bytes(),
            "https://files.example.com/big.pdf": PdfFetchError("PDF exceeds limit", status_code=413),
            "https://files.example.com/tpl.json": _sample_template(),
            "https://files.example.com/empty-tpl.json": {"title": "空模板"},
            "https://files.example.com/bad-json.json": b"{invalid",
        }
    )
    app = create_app(
        settings=Settings(pdf_max_size_mb=1),
        ocr_client=_FakeOcrClient(lambda _b, _f: "同意批复，全长58.7公里\n"),
        llm_client=_fake_llm_client('{"K039": "无效选项", "K043A": "58.7"}'),
        pdf_fetcher=fetcher,
    )

    with TestClient(app) as client:
        inline_obj_resp = client.post(
            "/api/v1/extract",
            json={
                "documents": [{"url": "https://files.example.com/test.pdf"}],
                "template": _sample_template(),
            },
        )
        assert inline_obj_resp.status_code == 422

        bad_tpl_struct = client.post(
            "/api/v1/extract",
            json={
                "documents": [{"url": "https://files.example.com/test.pdf"}],
                "template": "https://files.example.com/empty-tpl.json",
            },
        )
        assert bad_tpl_struct.status_code == 400
        assert fetcher.requested_pdf_urls == []

        bad_tpl_json = client.post(
            "/api/v1/extract",
            json={
                "documents": [{"url": "https://files.example.com/test.pdf"}],
                "template": "https://files.example.com/bad-json.json",
            },
        )
        assert bad_tpl_json.status_code == 400
        assert fetcher.requested_pdf_urls == []

        empty_docs = client.post(
            "/api/v1/extract",
            json={
                "documents": [],
                "template": "https://files.example.com/tpl.json",
            },
        )
        assert empty_docs.status_code == 422

        resp = client.post(
            "/api/v1/extract",
            json={
                "documents": [{"url": "https://files.example.com/test.pdf"}],
                "template": "https://files.example.com/tpl.json",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["filenames"] == ["test.pdf"]
        assert data["sources"] == ["https://files.example.com/test.pdf"]
        assert data["template_name"] == "工可立项批复"
        assert [list(item.keys()) for item in data["data"]["fields"]] == [
            ["key", "label", "type", "value"] for _ in data["data"]["fields"]
        ]
        assert data["data"]["fields"][0]["value"] == ""
        assert data["data"]["fields"][1]["value"] == 58.7
        assert len(data["warnings"]) == 1

        too_large = client.post(
            "/api/v1/extract",
            json={
                "documents": [{"url": "https://files.example.com/big.pdf"}],
                "template": "https://files.example.com/tpl.json",
            },
        )
        assert too_large.status_code == 413


def test_extract_endpoint_supports_multiple_urls_and_data_sources():
    tpl = {
        "title": "项目基本情况报告",
        "fields": [
            {
                "key": "K120A",
                "label": "参建单位",
                "type": "text",
                "value": "",
                "DataSource": "填数据来源的地址",
            }
        ],
    }

    fetcher = _FakePdfFetcher(
        {
            "https://oss.internal/bucket/a.pdf?sign=1": _make_pdf_bytes(),
            "https://oss.internal/bucket/b.pdf?sign=2": _make_pdf_bytes(),
            "https://files.example.com/report.json": tpl,
        }
    )
    ocr_texts = iter(["建设单位：甲单位\n", "设计单位：乙设计院\n"])
    app = create_app(
        ocr_client=_FakeOcrClient(lambda _b, _f: next(ocr_texts)),
        llm_client=_fake_llm_client(
            json.dumps(
                {
                    "K120A": {
                        "value": "建设单位：甲单位；设计单位：乙设计院",
                        "DataSource": "https://files.example.com/1.pdf 第1页；https://files.example.com/2.pdf 第1页",
                    }
                },
                ensure_ascii=False,
            )
        ),
        pdf_fetcher=fetcher,
    )

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/extract",
            json={
                "documents": [
                    {
                        "url": "https://oss.internal/bucket/a.pdf?sign=1",
                        "source": "https://files.example.com/1.pdf",
                        "filename": "a.pdf",
                    },
                    {
                        "url": "https://oss.internal/bucket/b.pdf?sign=2",
                        "source": "https://files.example.com/2.pdf",
                        "filename": "b.pdf",
                    },
                ],
                "template": "https://files.example.com/report.json",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["filenames"] == ["a.pdf", "b.pdf"]
        assert body["sources"] == [
            "https://files.example.com/1.pdf",
            "https://files.example.com/2.pdf",
        ]
        assert "# 文档来源：https://files.example.com/1.pdf" in body["markdown"]
        assert "# 文档来源：https://files.example.com/2.pdf" in body["markdown"]
        assert body["data"]["fields"][0]["value"] == "建设单位：甲单位；设计单位：乙设计院"
        assert (
            body["data"]["fields"][0]["DataSource"]
            == "https://files.example.com/1.pdf 第1页；https://files.example.com/2.pdf 第1页"
        )
        assert body["warnings"] == []


def test_extract_endpoint_with_local_root_add_project_template_and_real_pdf():
    repo_root = Path(__file__).resolve().parents[1]
    expected_pdf_len = (repo_root / "6.1工可批复.pdf").stat().st_size

    captured_kwargs: dict = {}
    ocr_calls: list[tuple[int, str]] = []

    def fake_ocr(raw_bytes: bytes, filename: str) -> str:
        assert len(raw_bytes) > 0
        ocr_calls.append((len(raw_bytes), filename))
        return "\n".join(
            [
                "四川省发展和改革委员会文件 川发改基础〔2019〕368号",
                "关于国道350线广安枣山至武胜段公路改建工程可行性研究报告的批复",
                "一、项目名称：国道350线广安枣山至武胜段公路改建工程。",
                "三、项目路线起于广安区枣山镇，止于宝箴塞乡，接既有国道350线。",
                "六、项目法人为广安交通投资建设开发集团有限责任公司。",
            ]
        )

    def fake_create(**kwargs):
        captured_kwargs.update(kwargs)
        payload = {
            "项目名称": "国道350线广安枣山至武胜段公路改建工程",
            "所属区域": "广安市",
            "所属单位.市州": "广安市",
            "所属单位.单位名称": "广安交通投资建设开发集团有限责任公司",
            "路线等级": "普通国道",
            "建设性质": "改建",
        }
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))
                )
            ]
        )

    app = create_app(
        settings=Settings(pdf_local_root=repo_root),
        ocr_client=_FakeOcrClient(fake_ocr),
        llm_client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))),
    )
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/extract",
            json={
                "documents": [{"url": "6.1工可批复.pdf"}],
                "template": "添加项目(1).json",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["filenames"] == ["6.1工可批复.pdf"]
        assert body["sources"] == ["6.1工可批复.pdf"]
        assert body["template_name"] == "添加项目"
        assert body["warnings"] == []
        assert ocr_calls == [(expected_pdf_len, "6.1工可批复.pdf")]

        user_prompt = captured_kwargs["messages"][1]["content"]
        assert "所属单位.市州" in user_prompt
        assert "所属单位.单位名称" in user_prompt
        assert "普通国道/普通省道" in user_prompt
        assert "新建/改建/扩建" in user_prompt

        data = body["data"]
        assert data["title"] == "添加项目"
        assert data["项目名称"]["value"] == "国道350线广安枣山至武胜段公路改建工程"
        assert data["所属区域"]["value"] == "广安市"
        assert data["所属单位"]["properties"]["市州"]["value"] == "广安市"
        assert (
            data["所属单位"]["properties"]["单位名称"]["value"]
            == "广安交通投资建设开发集团有限责任公司"
        )
        assert data["路线等级"]["value"] == "普通国道"
        assert data["建设性质"]["value"] == "改建"

        tpl_traversal = client.post(
            "/api/v1/extract",
            json={
                "documents": [{"url": "6.1工可批复.pdf"}],
                "template": "../secret.json",
            },
        )
        assert tpl_traversal.status_code == 400


def test_extract_from_markdown_endpoint():
    fetcher = _FakePdfFetcher({"https://files.example.com/tpl.json": _sample_template()})
    app = create_app(
        ocr_client=_FakeOcrClient(),
        llm_client=_fake_llm_client('{"K039": "已批复", "K043A": 63.52}'),
        pdf_fetcher=fetcher,
    )
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/extract-from-markdown",
            json={
                "markdown": "## 第 1 页\n同意批复，全长63.52公里。",
                "template": "https://files.example.com/tpl.json",
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert [list(item.keys()) for item in body["data"]["fields"]] == [
        ["key", "label", "type", "value"] for _ in body["data"]["fields"]
    ]
    assert body["data"]["fields"][0]["value"] == "已批复"
    assert body["data"]["fields"][1]["value"] == 63.52
    assert body["warnings"] == []


def test_extract_from_markdown_supports_nested_schema_and_rejects_invalid_template():
    repo_root = Path(__file__).resolve().parents[1]
    app = create_app(
        settings=Settings(pdf_local_root=repo_root),
        ocr_client=_FakeOcrClient(),
        llm_client=_fake_llm_client(
            json.dumps(
                {
                    "项目名称": "国道350线广安枣山至武胜段公路改建工程",
                    "所属区域": "广安市",
                    "所属单位.市州": "广安市",
                    "所属单位.单位名称": "广安交通投资建设开发集团有限责任公司",
                    "路线等级": "普通国道",
                    "建设性质": "改建",
                },
                ensure_ascii=False,
            )
        ),
    )
    with TestClient(app) as client:
        ok_resp = client.post(
            "/api/v1/extract-from-markdown",
            json={
                "markdown": "## 第 1 页\n关于国道350线广安枣山至武胜段公路改建工程可行性研究报告的批复\n项目法人为广安交通投资建设开发集团有限责任公司。",
                "template": "添加项目(1).json",
            },
        )
        assert ok_resp.status_code == 200
        ok_body = ok_resp.json()
        assert ok_body["template_name"] == "添加项目"
        assert ok_body["data"]["所属单位"]["properties"]["市州"]["value"] == "广安市"
        assert ok_body["warnings"] == []

        inline_resp = client.post(
            "/api/v1/extract-from-markdown",
            json={
                "markdown": "## 第 1 页\n内容",
                "template": {"title": "内联对象"},
            },
        )
        assert inline_resp.status_code == 422


def test_ocr_endpoint_supports_pdf_local_root_and_blocks_traversal():
    repo_root = Path(__file__).resolve().parents[1]
    app = create_app(
        settings=Settings(pdf_local_root=repo_root),
        ocr_client=_FakeOcrClient(lambda b, fn: f"bytes={len(b)} name={fn}\n"),
        llm_client=_fake_llm_client("{}"),
    )
    with TestClient(app) as client:
        ok_resp = client.post("/api/v1/ocr", json={"url": "6.1工可批复.pdf"})
        assert ok_resp.status_code == 200
        ok_body = ok_resp.json()
        assert ok_body["filename"] == "6.1工可批复.pdf"
        assert "name=6.1工可批复.pdf" in ok_body["markdown"]

        traversal_resp = client.post("/api/v1/ocr", json={"url": "../outside.pdf"})
        assert traversal_resp.status_code == 400
