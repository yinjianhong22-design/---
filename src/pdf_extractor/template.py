"""Template parsing, extraction rule formatting, and value validation."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

_NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_EXCLUDED_OUTPUT_FIELD_KEYS = frozenset({"placeholder", "options", "hintLines"})


def field_needs_data_source(field: dict[str, Any]) -> bool:
    """Return whether a template field requires DataSource provenance output."""
    return "DataSource" in field


def _is_fields_template(template: dict[str, Any]) -> bool:
    """Return whether template uses the top-level 'fields' list format."""
    return isinstance(template.get("fields"), list)


def _is_valid_schema_node(node: Any) -> bool:
    """Validate a node in a nested object-schema template."""
    if not isinstance(node, dict):
        return False
    if "properties" in node:
        props = node["properties"]
        return (
            isinstance(props, dict)
            and bool(props)
            and all(_is_valid_schema_node(child) for child in props.values())
        )
    return (isinstance(node.get("type"), str) and bool(node["type"].strip())) or ("value" in node)


def _extract_option_values(field: dict[str, Any]) -> list[str]:
    """Validate and extract non-empty string option values from a field definition."""
    raw_options = field.get("options")
    if raw_options is None:
        return []
    if not isinstance(raw_options, list) or not all(isinstance(opt, str) for opt in raw_options):
        raise ValueError("Invalid field 'options': expected a list of strings.")
    return [opt.strip() for opt in raw_options if opt.strip()]


def validate_template(template: Any) -> dict[str, Any]:
    """Validate either a 'fields'-list template or a nested object-schema template."""
    if not isinstance(template, dict):
        raise ValueError("Invalid template structure: expected a JSON object.")
    if "fields" in template:
        if not isinstance(template["fields"], list):
            raise ValueError("Invalid template structure: expected an object with a 'fields' list.")
        for field in template["fields"]:
            if not isinstance(field, dict):
                raise ValueError(
                    "Invalid template structure: expected each field in 'fields' to be an object."
                )
            _extract_option_values(field)
        return template
    entries = {k: v for k, v in template.items() if k != "title"}
    if not entries or not all(_is_valid_schema_node(v) for v in entries.values()):
        raise ValueError(
            "Invalid template structure: expected an object with a 'fields' list or schema field definitions."
        )
    for _, leaf in _iter_template_schema_leaves(template):
        _extract_option_values(leaf)
    return template


def _iter_schema_leaves(
    mapping: dict[str, Any],
    prefix: tuple[str, ...] = (),
) -> Iterator[tuple[tuple[str, ...], dict[str, Any]]]:
    """Yield (path_tuple, leaf_dict) for every leaf field in a nested schema mapping."""
    for name, node in mapping.items():
        path = (*prefix, name)
        if isinstance(node, dict) and isinstance(node.get("properties"), dict):
            yield from _iter_schema_leaves(node["properties"], path)
        elif isinstance(node, dict):
            yield path, node


def _iter_template_schema_leaves(
    template: dict[str, Any],
) -> Iterator[tuple[tuple[str, ...], dict[str, Any]]]:
    """Yield (path_tuple, leaf_dict) for a nested object-schema template, skipping 'title'."""
    entries = {k: v for k, v in template.items() if k != "title"}
    yield from _iter_schema_leaves(entries)


def template_has_data_source(template: dict[str, Any]) -> bool:
    """Return whether any field in the template requires DataSource provenance."""
    if _is_fields_template(template):
        return any(field_needs_data_source(field) for field in template.get("fields", []))
    return any(field_needs_data_source(leaf) for _, leaf in _iter_template_schema_leaves(template))


def load_template(template_path: Path) -> dict[str, Any]:
    """Load and validate a JSON form template using UTF-8 encoding."""
    content = template_path.read_text(encoding="utf-8")
    data = json.loads(content)
    try:
        return validate_template(data)
    except ValueError as exc:
        raise ValueError(f"Invalid template format ({template_path}): {exc}") from exc


def _append_field_constraint_lines(parts: list[str], field: dict[str, Any]) -> None:
    """Append shared constraint lines (options, hints, DataSource) for a field rule."""
    option_values = _extract_option_values(field)
    if option_values:
        parts.append(f"   可选值（必须严格从以下值中选其一，无法判断填\"\"）：{' | '.join(option_values)}")

    hint_lines = field.get("hintLines") or []
    if hint_lines:
        joined_hints = "；".join(str(item).strip() for item in hint_lines if str(item).strip())
        parts.append(f"   填写规范：{joined_hints}")

    extract_hint = field.get("extractHint")
    if extract_hint:
        parts.append(f"   补充提取规则：{extract_hint}")

    if field_needs_data_source(field):
        parts.append(
            "   数据来源要求：必须返回 `DataSource`，填写命中内容的精确 `# 文档来源：<地址>` 地址"
            "（可附带页码，如 `<地址> 第2页`；多文档来源用中文分号 `；` 拼接；未提取到值时填 `\"\"`）"
        )


def build_extraction_rules(template: dict[str, Any]) -> str:
    """Compile a JSON template into structured extraction rules for the LLM."""
    title = template.get("title", "未命名表单")
    lines: list[str] = [f"文档类型/表单名称：{title}", "需要提取的字段规则如下："]

    if _is_fields_template(template):
        for idx, field in enumerate(template.get("fields", []), start=1):
            key = field.get("key", "")
            label = field.get("label", "")
            field_type = field.get("type", "text")
            parts = [f"{idx}. key=\"{key}\" | 字段名称：{label} | 类型：{field_type}"]
            _append_field_constraint_lines(parts, field)
            lines.extend(parts)
    else:
        for idx, (path, leaf) in enumerate(_iter_template_schema_leaves(template), start=1):
            key = ".".join(path)
            label = " / ".join(path)
            field_type = str(leaf.get("type", "string"))
            parts = [f"{idx}. key=\"{key}\" | 字段名称：{label} | 类型：{field_type}"]
            example_val = leaf.get("value")
            if isinstance(example_val, str) and example_val.strip():
                parts.append(
                    f"   取值示例/说明（仅供参考格式或候选值，切勿原样照抄占位符）：{example_val.strip()}"
                )
            _append_field_constraint_lines(parts, leaf)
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


def _split_raw_entry(raw: Any) -> tuple[Any, Any]:
    if isinstance(raw, dict) and ("value" in raw or "DataSource" in raw or "dataSource" in raw):
        raw_val = raw.get("value")
        raw_source = raw.get("DataSource") if "DataSource" in raw else raw.get("dataSource")
        return raw_val, raw_source
    return raw, None


def _coerce_field_value(
    raw_val: Any,
    field: dict[str, Any],
    key: str,
    display_label: str,
    warnings: list[str],
) -> Any:
    """Validate and coerce an extracted raw value according to field type and options."""
    field_type = str(field.get("type", "text")).strip()

    if field_type == "number":
        if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
            return None
        parsed = _parse_number(raw_val)
        if parsed is None:
            warnings.append(
                f"字段 {key}({display_label}) 期望数值类型，无法解析：{raw_val!r}，已置为 null"
            )
            return None
        return parsed

    if field_type == "integer":
        if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
            return None
        parsed = _parse_number(raw_val)
        if parsed is None or (isinstance(parsed, float) and not parsed.is_integer()):
            warnings.append(
                f"字段 {key}({display_label}) 期望整数类型，无法解析：{raw_val!r}，已置为 null"
            )
            return None
        return int(parsed)

    if field_type == "select":
        valid_values = set(_extract_option_values(field))
        if raw_val is None or not str(raw_val).strip():
            return ""
        candidate = str(raw_val).strip()
        if valid_values and candidate not in valid_values:
            warnings.append(
                f"字段 {key}({display_label}) 返回值 {candidate!r} 不在允许选项内，已置为空字符串"
            )
            return ""
        return candidate

    type_parts = {part.strip().lower() for part in field_type.split("/")}
    if "integer" in type_parts and isinstance(raw_val, int) and not isinstance(raw_val, bool):
        return raw_val

    return "" if raw_val is None else str(raw_val).strip()


def _resolve_data_source(
    value: Any,
    raw_source: Any,
    key: str,
    display_label: str,
    valid_sources: list[str],
    warnings: list[str],
) -> str:
    """Validate and normalize DataSource provenance for a populated field value."""
    if value is None or value == "":
        return ""
    data_source = "" if raw_source is None else str(raw_source).strip()
    if not data_source:
        warnings.append(f"字段 {key}({display_label}) 未返回 DataSource，已置为空字符串")
    elif valid_sources and not any(src in data_source for src in valid_sources):
        warnings.append(
            f"字段 {key}({display_label}) 的 DataSource {data_source!r} 未匹配到本次输入文档地址"
        )
    return data_source


def _lookup_schema_raw_value(raw_values: dict[str, Any], path: tuple[str, ...]) -> Any:
    """Look up a leaf value by dot-path first, falling back to nested dict traversal."""
    dot_key = ".".join(path)
    if dot_key in raw_values:
        return raw_values[dot_key]

    current: Any = raw_values
    for seg in path:
        if not isinstance(current, dict):
            return None
        if seg in current:
            current = current[seg]
        elif isinstance(current.get("properties"), dict) and seg in current["properties"]:
            current = current["properties"][seg]
        else:
            return None
    return current


def _fill_schema_mapping(
    mapping: dict[str, Any],
    raw_values: dict[str, Any],
    valid_sources: list[str],
    warnings: list[str],
    prefix: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Recursively fill a nested object-schema mapping without mutating input."""
    filled_mapping: dict[str, Any] = {}
    for name, node in mapping.items():
        path = (*prefix, name)
        if isinstance(node, dict) and isinstance(node.get("properties"), dict):
            filled_node = {
                k: copy.deepcopy(v)
                for k, v in node.items()
                if k != "properties"
            }
            filled_node["properties"] = _fill_schema_mapping(
                node["properties"],
                raw_values,
                valid_sources,
                warnings,
                prefix=path,
            )
            filled_mapping[name] = filled_node
        elif isinstance(node, dict):
            key = ".".join(path)
            display_label = " / ".join(path)
            raw = _lookup_schema_raw_value(raw_values, path)
            raw_val, raw_source = _split_raw_entry(raw)
            value = _coerce_field_value(raw_val, node, key, display_label, warnings)
            filled_leaf: dict[str, Any] = {
                k: copy.deepcopy(v)
                for k, v in node.items()
                if k not in _EXCLUDED_OUTPUT_FIELD_KEYS
            }
            filled_leaf["value"] = value
            if field_needs_data_source(node):
                filled_leaf["DataSource"] = _resolve_data_source(
                    value, raw_source, key, display_label, valid_sources, warnings
                )
            filled_mapping[name] = filled_leaf
        else:
            filled_mapping[name] = copy.deepcopy(node)
    return filled_mapping


def apply_extracted_values(
    template: dict[str, Any],
    raw_values: dict[str, Any],
    allowed_sources: Sequence[str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate extracted values against template constraints and return a filled copy.

    For ``fields``-list templates, each item in ``fields`` preserves all original
    template keys except ``placeholder``, ``options``, and ``hintLines``, with
    ``value`` updated (and ``DataSource`` populated when present in the field schema).
    For nested object-schema templates, the nested structure is preserved with each
    leaf field's ``value`` (and optional ``DataSource``) updated.
    """
    warnings: list[str] = []
    valid_sources = [s for s in (allowed_sources or []) if s]

    if not _is_fields_template(template):
        filled: dict[str, Any] = {}
        if "title" in template:
            filled["title"] = copy.deepcopy(template["title"])
        entries = {k: v for k, v in template.items() if k != "title"}
        filled.update(_fill_schema_mapping(entries, raw_values, valid_sources, warnings))
        return filled, warnings

    filled = {
        k: copy.deepcopy(v) for k, v in template.items() if k != "fields"
    }
    filled_fields: list[dict[str, Any]] = []

    for field in template.get("fields", []):
        key = field.get("key", "")
        label = field.get("label", "")
        display_label = label or key
        needs_source = field_needs_data_source(field)

        raw_val, raw_source = _split_raw_entry(raw_values.get(key))
        value = _coerce_field_value(raw_val, field, key, display_label, warnings)

        filled_field: dict[str, Any] = {
            k: copy.deepcopy(v)
            for k, v in field.items()
            if k not in _EXCLUDED_OUTPUT_FIELD_KEYS
        }
        filled_field["value"] = value

        if needs_source:
            filled_field["DataSource"] = _resolve_data_source(
                value, raw_source, key, display_label, valid_sources, warnings
            )

        filled_fields.append(filled_field)

    filled["fields"] = filled_fields
    return filled, warnings
