from types import SimpleNamespace

from pdf_extractor.config import Settings
from pdf_extractor.extractor import _parse_json_object, extract_fields_from_markdown


class _FakeCompletions:
    def __init__(self, payload: str):
        self.payload = payload
        self.last_kwargs = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.payload))]
        )


def _fake_client(payload: str):
    completions = _FakeCompletions(payload)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def test_parse_json_object_strips_code_fence():
    raw = '```json\n{"K039": "已批复", "K043A": 63.52}\n```'
    assert _parse_json_object(raw) == {"K039": "已批复", "K043A": 63.52}


def test_extract_fields_from_markdown_calls_openai_compatible_client():
    template = {
        "title": "工可立项批复",
        "fields": [
            {
                "key": "K039",
                "label": "办理情况",
                "type": "select",
                "value": "",
                "options": ["已批复"],
            },
            {
                "key": "K043A",
                "label": "里程长度（公里）",
                "type": "number",
                "value": None,
            },
        ],
    }
    client, completions = _fake_client('{"K039": "已批复", "K043A": "63.52"}')
    settings = Settings(llm_model="qwen2.5:7b")

    filled, warnings = extract_fields_from_markdown(
        markdown="## 第 1 页\n全长63.52公里，同意批复。",
        template=template,
        settings=settings,
        client=client,
    )
    assert warnings == []
    assert [list(item.keys()) for item in filled["fields"]] == [
        ["key", "label", "type", "value"] for _ in filled["fields"]
    ]
    assert filled["fields"][0]["value"] == "已批复"
    assert filled["fields"][1]["value"] == 63.52
    assert completions.last_kwargs["model"] == "qwen2.5:7b"
    assert completions.last_kwargs["response_format"] == {"type": "json_object"}


def test_extract_fields_from_markdown_with_data_source_template():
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
                "key": "K043A",
                "label": "里程长度（公里）",
                "type": "number",
                "value": None,
            },
        ],
    }
    client, completions = _fake_client(
        '{"K120A": {"value": "建设单位：广安市公路局", "DataSource": "https://files.example.com/a.pdf 第1页"}, "K043A": 55.8}'
    )
    settings = Settings(llm_model="qwen2.5:7b")

    filled, warnings = extract_fields_from_markdown(
        markdown="# 文档来源：https://files.example.com/a.pdf\n\n## 第 1 页\n建设单位：广安市公路局，全长55.8公里。",
        template=template,
        settings=settings,
        client=client,
        allowed_sources=["https://files.example.com/a.pdf"],
    )
    assert warnings == []
    assert filled["fields"][0]["value"] == "建设单位：广安市公路局"
    assert filled["fields"][0]["DataSource"] == "https://files.example.com/a.pdf 第1页"
    assert filled["fields"][1]["value"] == 55.8
    user_msg = completions.last_kwargs["messages"][1]["content"]
    assert "DataSource" in user_msg
