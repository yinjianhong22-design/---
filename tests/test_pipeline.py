import json
from types import SimpleNamespace

import pymupdf

from pdf_extractor.config import Settings
from pdf_extractor.pipeline import run_batch


def test_run_batch_skips_ocr_when_markdown_exists_and_writes_filled_json(tmp_path):
    pdf_path = tmp_path / "doc.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(pdf_path)
    doc.close()

    template_path = tmp_path / "tpl.json"
    original_template = {
        "title": "测试",
        "fields": [{"key": "K1", "label": "编制单位", "type": "text", "value": ""}],
    }
    template_path.write_text(json.dumps(original_template, ensure_ascii=False), encoding="utf-8")

    manifest_path = tmp_path / "tasks.json"
    manifest_path.write_text(
        json.dumps([{"pdf": "doc.pdf", "template": "tpl.json"}], ensure_ascii=False),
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

    def fail_if_called(_bytes):
        raise AssertionError("OCR should have been skipped")

    results = run_batch(
        manifest_path=manifest_path,
        output_dir=out_dir,
        settings=Settings(),
        skip_ocr_if_exists=True,
        ocr_engine=fail_if_called,
        llm_client=fake_client,
    )

    assert len(results) == 1
    assert results[0].json_path == out_dir / "json" / "tpl.filled.json"
    filled = json.loads(results[0].json_path.read_text(encoding="utf-8"))
    assert filled["fields"][0]["value"] == "某某设计院"
    # Original template must remain unmodified
    assert json.loads(template_path.read_text(encoding="utf-8"))["fields"][0]["value"] == ""
