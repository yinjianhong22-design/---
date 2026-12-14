"""LLM-based semantic field extraction from Markdown using OpenAI-compatible APIs."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from openai import OpenAI

from pdf_extractor.config import Settings
from pdf_extractor.template import (
    apply_extracted_values,
    build_extraction_rules,
    template_has_data_source,
)

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)

_SYSTEM_PROMPT = """你是一个精准的工程公文与台账信息抽取助手。
请阅读提供的文档 Markdown 内容，并严格按照给定的字段规则抽取或总结每个字段的值。

核心要求：
1. 只返回一个合法的 JSON 对象，键名必须严格对应字段规则中的 `key`（包含点号路径如 `所属单位.市州` 时，直接将该完整点号路径作为 JSON 键名），值为提取结果；不要输出解释性文字或 Markdown 代码块以外的内容。
2. 输入 Markdown 可能包含多份文档，分别以 `# 文档来源：<地址>` 开头、内部按 `# 第 X 页` 或 `## 第 X 页` 分页；请综合所有文档提取或汇总字段信息，单个字段也可融合多份文档中的事实。
3. `select` 类型字段：必须严格从给定 `options` 的值中选择完全一致的文本；如果原文信息不足以确定，返回空字符串 `""`。
4. `number` 类型字段：只返回纯数字（如 `63.52` 或 `48210`），不要带单位；注意单位换算（例如字段要求“（万元）”而原文为“亿元”时，乘以 10000；若原文为“万元”则直接取数值）；原文未提及返回 `null`。
5. `text` / `string` / `string / integer` 类型字段：遵循字段的“填写规范”、“补充提取规则”与“取值示例/说明”进行提取或简洁语义总结；若“取值示例/说明”以 `/` 给出候选项（如 `普通国道/普通省道`、`新建/改建/扩建`），请从中选择与文档事实最匹配的候选值；切勿在文档未提供信息时原样照抄占位示例，原文未提及返回 `""`。
6. 如果规则说明该字段需要返回 `DataSource`，则该字段在 JSON 中的值必须为对象 `{"value": <提取值>, "DataSource": "<来源地址，可附带页码>"}`；`DataSource` 必须使用文档中对应 `# 文档来源：` 后的精确地址（可附带页码，如 `<地址> 第2页`；来自多个文档时用中文分号 `；` 拼接）；若未提取到有效值（`value` 为 `""` 或 `null`），`DataSource` 必须返回 `""`。
7. 如果文档本身就是正式的批复文件（例如标题或正文明确为“……的批复”或“同意……”），则“办理情况”应判定为“已批复”；批复文号与批复日期按规范提取（如 `广发改行审〔2019〕25号，2019.04` 或按规范格式）。
8. 严禁编造或猜测原文未提供的事实或文档来源地址。"""


def _parse_json_object(content: str) -> dict[str, Any]:
    """Parse JSON object from model output, stripping optional code fences."""
    cleaned = content.strip()
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]

    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("LLM response JSON is not an object")
    return parsed


def extract_fields_from_markdown(
    markdown: str,
    template: dict[str, Any],
    settings: Settings,
    client: Any | None = None,
    allowed_sources: Sequence[str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Extract field values from Markdown according to template rules."""
    rules_text = build_extraction_rules(template)
    if template_has_data_source(template):
        closing_instruction = (
            "请严格按照规则输出 JSON 对象（要求返回 DataSource 的字段输出 "
            '{"value": ..., "DataSource": "..."}，其余字段直接输出 value）：'
        )
    else:
        closing_instruction = "请严格按照规则输出 JSON 对象（仅包含各字段 key 到 value 的映射）："

    user_prompt = (
        f"【提取规则】\n{rules_text}\n\n"
        f"【文档 Markdown 内容】\n{markdown}\n\n"
        f"{closing_instruction}"
    )

    llm_client = client or OpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        timeout=settings.llm_timeout,
    )

    response = llm_client.chat.completions.create(
        model=settings.llm_model,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=settings.llm_temperature,
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content or "{}"
    raw_values = _parse_json_object(content)
    return apply_extracted_values(template, raw_values, allowed_sources=allowed_sources)
