import pytest

from pdf_extractor.template import apply_extracted_values, build_extraction_rules, validate_template


def _sample_template() -> dict:
    return {
        "title": "测试表单",
        "fields": [
            {
                "key": "F_SELECT",
                "label": "办理情况",
                "type": "select",
                "value": "",
                "placeholder": "请选择",
                "options": [
                    "已批复",
                    "未批复",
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
                "customTag": "自定义元数据",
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
    assert filled["title"] == "测试表单"
    excluded = {"placeholder", "options", "hintLines"}
    assert all(excluded.isdisjoint(item.keys()) for item in filled["fields"])
    assert filled["fields"][0]["value"] == "已批复"
    assert filled["fields"][1]["value"] == 48210.5
    assert filled["fields"][2]["value"] == "二级公路，设计速度 60km/h"
    assert filled["fields"][2]["extractHint"] == "汇总主要技术指标"
    assert filled["fields"][2]["customTag"] == "自定义元数据"
    assert template["fields"][0]["value"] == ""
    assert "options" in template["fields"][0]
    assert "placeholder" in template["fields"][0]
    assert "hintLines" in template["fields"][2]


def test_apply_extracted_values_rejects_invalid_select_and_number():
    filled, warnings = apply_extracted_values(
        _sample_template(),
        {
            "F_SELECT": "批复中",
            "F_NUM": "暂无数据",
            "F_TEXT": None,
        },
    )
    excluded = {"placeholder", "options", "hintLines"}
    assert all(excluded.isdisjoint(item.keys()) for item in filled["fields"])
    assert filled["fields"][0]["value"] == ""
    assert filled["fields"][1]["value"] is None
    assert filled["fields"][2]["value"] == ""
    assert filled["fields"][2]["customTag"] == "自定义元数据"
    assert len(warnings) == 2


def test_apply_extracted_values_handles_data_source_validation():
    template = {
        "title": "项目基本情况报告",
        "fields": [
            {
                "key": "K120A",
                "label": "参建单位",
                "type": "text",
                "value": "",
                "DataSource": "填数据来源的地址",
            },
            {
                "key": "K137",
                "label": "资金构成及安排情况",
                "type": "text",
                "value": "",
                "DataSource": "填数据来源的地址",
            },
            {
                "key": "K148",
                "label": "征地拆迁",
                "type": "text",
                "value": "",
                "DataSource": "填数据来源的地址",
            },
            {
                "key": "K155A",
                "label": "形象进度",
                "type": "text",
                "value": "",
                "DataSource": "填数据来源的地址",
            },
        ],
    }
    rules = build_extraction_rules(template)
    assert "DataSource" in rules
    assert "# 文档来源：<地址>" in rules

    filled, warnings = apply_extracted_values(
        template,
        {
            "K120A": {
                "value": "建设单位：广安市公路局；设计单位：四川院",
                "DataSource": "https://files.example.com/a.pdf 第1页；https://files.example.com/b.pdf 第2页",
            },
            "K137": {
                "value": "",
                "DataSource": "https://files.example.com/a.pdf",
            },
            "K148": {
                "value": "征地完成92%",
                "DataSource": "",
            },
            "K155A": {
                "value": "路基完成68%",
                "DataSource": "https://unknown.example.com/c.pdf",
            },
        },
        allowed_sources=[
            "https://files.example.com/a.pdf",
            "https://files.example.com/b.pdf",
        ],
    )
    assert filled["fields"][0]["value"] == "建设单位：广安市公路局；设计单位：四川院"
    assert (
        filled["fields"][0]["DataSource"]
        == "https://files.example.com/a.pdf 第1页；https://files.example.com/b.pdf 第2页"
    )
    assert filled["fields"][1]["value"] == ""
    assert filled["fields"][1]["DataSource"] == ""
    assert filled["fields"][2]["DataSource"] == ""
    assert filled["fields"][3]["DataSource"] == "https://unknown.example.com/c.pdf"
    assert len(warnings) == 2
    assert "未返回 DataSource" in warnings[0]
    assert "未匹配到本次输入文档地址" in warnings[1]


def _add_project_schema_template() -> dict:
    return {
        "title": "添加项目",
        "项目名称": {
            "type": "string",
            "value": "如：XX市XX项目",
        },
        "所属区域": {
            "type": "string",
            "value": "选择的市州（如：成都市/510100）",
        },
        "所属单位": {
            "type": "object",
            "properties": {
                "市州": {
                    "type": "string",
                    "value": "根据所属区域自动带出（如：成都市）",
                },
                "单位名称": {
                    "type": "string",
                    "value": "如：公路管理局",
                },
            },
        },
        "路线等级": {
            "type": "string / integer",
            "value": "普通国道/普通省道",
        },
        "建设性质": {
            "type": "string / integer",
            "value": "新建/改建/扩建",
        },
    }


def test_validate_template_supports_fields_and_nested_schema():
    assert validate_template(_sample_template())["title"] == "测试表单"
    assert validate_template(_add_project_schema_template())["title"] == "添加项目"

    for invalid in (
        [],
        {},
        {"title": "only"},
        {"title": "bad", "x": "not-a-dict"},
        {"fields": "not-a-list"},
        {"title": "bad_props", "obj": {"type": "object", "properties": {}}},
        {"title": "bad_opts", "fields": [{"key": "F1", "type": "select", "options": [{"label": "a", "value": "a"}]}]},
        {"title": "bad_opts2", "fields": [{"key": "F1", "type": "select", "options": "a"}]},
    ):
        with pytest.raises(ValueError):
            validate_template(invalid)


def test_nested_schema_build_rules_and_apply_dot_or_nested_values():
    template = _add_project_schema_template()
    rules = build_extraction_rules(template)
    assert 'key="项目名称"' in rules
    assert 'key="所属单位.市州" | 字段名称：所属单位 / 市州 | 类型：string' in rules
    assert 'key="所属单位.单位名称" | 字段名称：所属单位 / 单位名称 | 类型：string' in rules
    assert "普通国道/普通省道" in rules
    assert "新建/改建/扩建" in rules

    filled_dot, warnings_dot = apply_extracted_values(
        template,
        {
            "项目名称": "国道350线广安枣山至武胜段公路改建工程",
            "所属区域": "广安市",
            "所属单位.市州": "广安市",
            "所属单位.单位名称": "广安交通投资建设开发集团有限责任公司",
            "路线等级": "普通国道",
            "建设性质": "改建",
        },
    )
    assert warnings_dot == []
    assert filled_dot["title"] == "添加项目"
    assert filled_dot["项目名称"]["value"] == "国道350线广安枣山至武胜段公路改建工程"
    assert filled_dot["所属单位"]["type"] == "object"
    assert filled_dot["所属单位"]["properties"]["市州"]["value"] == "广安市"
    assert (
        filled_dot["所属单位"]["properties"]["单位名称"]["value"]
        == "广安交通投资建设开发集团有限责任公司"
    )
    assert filled_dot["路线等级"]["value"] == "普通国道"
    assert filled_dot["建设性质"]["value"] == "改建"
    # Input template remains untouched
    assert template["项目名称"]["value"] == "如：XX市XX项目"
    assert template["所属单位"]["properties"]["市州"]["value"] == "根据所属区域自动带出（如：成都市）"

    # Also supports nested dict responses from LLM
    filled_nested, warnings_nested = apply_extracted_values(
        template,
        {
            "项目名称": "国道350线",
            "所属区域": "广安市",
            "所属单位": {
                "市州": "广安市",
                "单位名称": "广安交通投资建设开发集团有限责任公司",
            },
            "路线等级": "普通国道",
            "建设性质": "改建",
        },
    )
    assert warnings_nested == []
    assert filled_nested["所属单位"]["properties"]["市州"]["value"] == "广安市"
    assert (
        filled_nested["所属单位"]["properties"]["单位名称"]["value"]
        == "广安交通投资建设开发集团有限责任公司"
    )
