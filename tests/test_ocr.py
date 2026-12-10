from types import SimpleNamespace

import pymupdf

from pdf_extractor.ocr import _extract_lines, pdf_to_markdown


def test_extract_lines_supports_rapidocr_v2_and_v1_formats():
    v2_output = SimpleNamespace(txts=("第一行", "", "第二行"))
    assert _extract_lines(v2_output) == ["第一行", "第二行"]

    v1_output = (
        [
            ([[0, 0], [10, 0], [10, 10], [0, 10]], "第三行", 0.99),
            ([[0, 12], [10, 12], [10, 22], [0, 22]], ("第四行", 0.98)),
        ],
        0.1,
    )
    assert _extract_lines(v1_output) == ["第三行", "第四行"]
    assert _extract_lines(None) == []


def test_pdf_to_markdown_uses_native_text_or_ocr_fallback(tmp_path):
    pdf_path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "This page has enough native text to skip OCR completely in test mode.")
    doc.new_page()  # blank page -> triggers OCR engine
    doc.save(pdf_path)
    doc.close()

    called = {"count": 0}

    def fake_ocr(img_bytes: bytes):
        called["count"] += 1
        assert img_bytes.startswith(b"\x89PNG")
        return SimpleNamespace(txts=["OCR 识别文本行"])

    md = pdf_to_markdown(pdf_path, min_text_chars=20, ocr_engine=fake_ocr)
    assert called["count"] == 1
    assert "## 第 1 页" in md
    assert "enough native text" in md
    assert "## 第 2 页" in md
    assert "OCR 识别文本行" in md
