from pdf_extractor.template import apply_extracted_values, build_extraction_rules


def _sample_template() -> dict:
    return {
        "title": "测试表单",
        "fields": [
            {
                "key": "F_SELECT",
                "label": "办理情况",
                "type": "select",
                "value": "",
                "options": [
                    {"label": "已批复", "value": "已批复"},
                    {"label": "未批复", "value": "未批复"},
                ],
            },
            {
                "key": "F_NUM",
                "label": "估算总投资（万元）",
                "type": "number",
                "value": None,
            },
            {
                "key": "F_TEXT",
                "label": "技术标准",
                "type": "text",
                "value": "",
                "hintLines": ["如：二级公路，设计速度 60km/h"],
                "extractHint": "汇总主要技术指标",
            },
        ],
    }


def test_build_extraction_rules_includes_options_and_hints():
    rules = build_extraction_rules(_sample_template())
    assert "测试表单" in rules
    assert "F_SELECT" in rules
    assert "已批复 | 未批复" in rules
    assert "如：二级公路，设计速度 60km/h" in rules
    assert "汇总主要技术指标" in rules


def test_apply_extracted_values_validates_types_and_options():
    template = _sample_template()
    filled, warnings = apply_extracted_values(
        template,
        {
            "F_SELECT": "已批复",
            "F_NUM": "48,210.5 万元",
            "F_TEXT": "二级公路，设计速度 60km/h",
        },
    )
    assert warnings == []
    assert filled["fields"][0]["value"] == "已批复"
    assert filled["fields"][1]["value"] == 48210.5
    assert filled["fields"][2]["value"] == "二级公路，设计速度 60km/h"
    assert template["fields"][0]["value"] == ""


def test_apply_extracted_values_rejects_invalid_select_and_number():
    filled, warnings = apply_extracted_values(
        _sample_template(),
        {
            "F_SELECT": "批复中",
            "F_NUM": "暂无数据",
            "F_TEXT": None,
        },
    )
    assert filled["fields"][0]["value"] == ""
    assert filled["fields"][1]["value"] is None
    assert filled["fields"][2]["value"] == ""
    assert len(warnings) == 2
