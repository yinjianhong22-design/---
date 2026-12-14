import json
from types import SimpleNamespace

from pdf_extractor.config import Settings
from pdf_extractor.pipeline import run_batch


def test_run_batch_skips_ocr_when_markdown_exists_and_writes_filled_json(tmp_path):
    pdf_path = tmp_path / "doc.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%%EOF\n")

    template_path = tmp_path / "tpl.json"
    original_template = {
        "title": "测试",
        "fields": [
            {
                "key": "K1",
                "label": "编制单位",
                "type": "text",
                "value": "",
                "placeholder": "请输入",
            }
        ],
    }
    template_path.write_text(json.dumps(original_template, ensure_ascii=False), encoding="utf-8")

    manifest_path = tmp_path / "tasks.json"
    manifest_path.write_text(
        json.dumps([{"pdfs": ["doc.pdf"], "template": "tpl.json"}], ensure_ascii=False),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    md_path = out_dir / "markdown" / "doc.md"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text("## 第 1 页\n编制单位：某某设计院\n", encoding="utf-8")

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **_: SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content='{"K1": "某某设计院"}'))]
                )
            )
        )
    )

    class FailIfCalledOcrClient:
        def ocr_pdf(self, _bytes: bytes, filename: str = "document.pdf") -> str:
            raise AssertionError(f"OCR should have been skipped ({filename})")

    results = run_batch(
        manifest_path=manifest_path,
        output_dir=out_dir,
        settings=Settings(),
        skip_ocr_if_exists=True,
        ocr_client=FailIfCalledOcrClient(),
        llm_client=fake_client,
    )

    assert len(results) == 1
    assert results[0].pdf_paths == [pdf_path]
    assert results[0].markdown_paths == [md_path]
    assert results[0].json_path == out_dir / "json" / "tpl.filled.json"
    filled = json.loads(results[0].json_path.read_text(encoding="utf-8"))
    assert list(filled["fields"][0].keys()) == ["key", "label", "type", "value"]
    assert filled["fields"][0]["value"] == "某某设计院"
    # Original template must remain unmodified
    persisted_template = json.loads(template_path.read_text(encoding="utf-8"))
    assert persisted_template["fields"][0]["value"] == ""
    assert persisted_template["fields"][0]["placeholder"] == "请输入"


def test_run_batch_calls_ocr_client_and_writes_markdown(tmp_path):
    pdf_path = tmp_path / "remote_doc.pdf"
    pdf_bytes = b"%PDF-1.4\n%%EOF\n"
    pdf_path.write_bytes(pdf_bytes)

    template_path = tmp_path / "tpl.json"
    template_path.write_text(
        json.dumps(
            {
                "title": "测试",
                "fields": [{"key": "K1", "label": "编制单位", "type": "text", "value": ""}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    manifest_path = tmp_path / "tasks.json"
    manifest_path.write_text(
        json.dumps([{"pdfs": ["remote_doc.pdf"], "template": "tpl.json"}], ensure_ascii=False),
        encoding="utf-8",
    )

    calls: list[tuple[bytes, str]] = []

    class RecordingOcrClient:
        def ocr_pdf(self, raw_bytes: bytes, filename: str = "document.pdf") -> str:
            calls.append((raw_bytes, filename))
            return "# 远程识别\n编制单位：甲设计院\n"

    fake_llm = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **_: SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content='{"K1": "甲设计院"}'))]
                )
            )
        )
    )

    out_dir = tmp_path / "out"
    results = run_batch(
        manifest_path=manifest_path,
        output_dir=out_dir,
        settings=Settings(),
        skip_ocr_if_exists=False,
        ocr_client=RecordingOcrClient(),
        llm_client=fake_llm,
    )

    assert calls == [(pdf_bytes, "remote_doc.pdf")]
    expected_md = out_dir / "markdown" / "remote_doc.md"
    assert results[0].markdown_paths == [expected_md]
    assert expected_md.read_text(encoding="utf-8") == "# 远程识别\n编制单位：甲设计院\n"


def test_run_batch_supports_multiple_pdfs_and_data_sources(tmp_path):
    pdf1 = tmp_path / "doc1.pdf"
    pdf2 = tmp_path / "doc2.pdf"
    for p in (pdf1, pdf2):
        p.write_bytes(b"%PDF-1.4\n%%EOF\n")

    template_path = tmp_path / "report.json"
    template_path.write_text(
        json.dumps(
            {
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
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    manifest_path = tmp_path / "tasks.json"
    manifest_path.write_text(
        json.dumps(
            [
                {
                    "pdfs": ["doc1.pdf", "doc2.pdf"],
                    "sources": ["https://files.example.com/1.pdf", "https://files.example.com/2.pdf"],
                    "template": "report.json",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    md_dir = out_dir / "markdown"
    md_dir.mkdir(parents=True, exist_ok=True)
    (md_dir / "doc1.md").write_text("## 第 1 页\n建设单位：甲", encoding="utf-8")
    (md_dir / "doc2.md").write_text("## 第 1 页\n设计单位：乙", encoding="utf-8")

    captured_prompts: list[str] = []

    def fake_create(**kwargs):
        captured_prompts.append(kwargs["messages"][1]["content"])
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=json.dumps(
                            {
                                "K120A": {
                                    "value": "建设单位：甲；设计单位：乙",
                                    "DataSource": "https://files.example.com/1.pdf 第1页；https://files.example.com/2.pdf 第1页",
                                }
                            },
                            ensure_ascii=False,
                        )
                    )
                )
            ]
        )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))

    results = run_batch(
        manifest_path=manifest_path,
        output_dir=out_dir,
        settings=Settings(),
        skip_ocr_if_exists=True,
        llm_client=fake_client,
    )

    assert len(results) == 1
    assert results[0].sources == [
        "https://files.example.com/1.pdf",
        "https://files.example.com/2.pdf",
    ]
    assert results[0].warnings == []
    assert "# 文档来源：https://files.example.com/1.pdf" in captured_prompts[0]
    assert "# 文档来源：https://files.example.com/2.pdf" in captured_prompts[0]
    filled = json.loads(results[0].json_path.read_text(encoding="utf-8"))
    assert filled["fields"][0]["value"] == "建设单位：甲；设计单位：乙"
    assert (
        filled["fields"][0]["DataSource"]
        == "https://files.example.com/1.pdf 第1页；https://files.example.com/2.pdf 第1页"
    )
