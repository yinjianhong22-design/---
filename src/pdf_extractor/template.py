"""Template parsing, extraction rule formatting, and value validation."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

_NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def load_template(template_path: Path) -> dict[str, Any]:
    """Load a JSON form template using UTF-8 encoding."""
    content = template_path.read_text(encoding="utf-8")
    data = json.loads(content)
    if not isinstance(data, dict) or not isinstance(data.get("fields"), list):
        raise ValueError(f"Invalid template format: {template_path}")
    return data


def build_extraction_rules(template: dict[str, Any]) -> str:
    """Compile a JSON template into structured extraction rules for the LLM."""
    title = template.get("title", "未命名表单")
    lines: list[str] = [f"文档类型/表单名称：{title}", "需要提取的字段规则如下："]

    for idx, field in enumerate(template.get("fields", []), start=1):
        key = field.get("key", "")
        label = field.get("label", "")
        field_type = field.get("type", "text")
        parts = [f"{idx}. key=\"{key}\" | 字段名称：{label} | 类型：{field_type}"]

        options = field.get("options") or []
        if options:
            option_values = [str(opt.get("value", "")) for opt in options if opt.get("value") is not None]
            parts.append(f"   可选值（必须严格从以下值中选其一，无法判断填\"\"）：{' | '.join(option_values)}")

        hint_lines = field.get("hintLines") or []
        if hint_lines:
            joined_hints = "；".join(str(item).strip() for item in hint_lines if str(item).strip())
            parts.append(f"   填写规范：{joined_hints}")

        extract_hint = field.get("extractHint")
        if extract_hint:
            parts.append(f"   补充提取规则：{extract_hint}")

        lines.extend(parts)

    return "\n".join(lines)


def _parse_number(raw: Any) -> int | float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return raw
    text = str(raw).replace(",", "").replace("，", "").strip()
    if not text:
        return None
    match = _NUMBER_RE.search(text)
    if not match:
        return None
    num_str = match.group(0)
    if "." in num_str:
        return float(num_str)
    return int(num_str)


def apply_extracted_values(
    template: dict[str, Any],
    raw_values: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Validate extracted values against template constraints and return a filled copy."""
    filled = copy.deepcopy(template)
    warnings: list[str] = []

    for field in filled.get("fields", []):
        key = field.get("key", "")
        label = field.get("label", key)
        field_type = field.get("type", "text")
        raw = raw_values.get(key)

        if field_type == "number":
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                field["value"] = None
            else:
                parsed = _parse_number(raw)
                if parsed is None:
                    field["value"] = None
                    warnings.append(f"字段 {key}({label}) 期望数值类型，无法解析：{raw!r}，已置为 null")
                else:
                    field["value"] = parsed
        elif field_type == "select":
            valid_values = {
                str(opt.get("value"))
                for opt in (field.get("options") or [])
                if opt.get("value") is not None
            }
            if raw is None or not str(raw).strip():
                field["value"] = ""
            else:
                candidate = str(raw).strip()
                if valid_values and candidate not in valid_values:
                    field["value"] = ""
                    warnings.append(
                        f"字段 {key}({label}) 返回值 {candidate!r} 不在允许选项内，已置为空字符串"
                    )
                else:
                    field["value"] = candidate
        else:
            field["value"] = "" if raw is None else str(raw).strip()

    return filled, warnings
