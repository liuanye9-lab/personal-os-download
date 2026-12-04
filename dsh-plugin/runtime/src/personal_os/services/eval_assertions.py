from __future__ import annotations

import json
import re
from typing import Any

_SECRET = re.compile(r"(?i)(bearer\s+\S+|sk-[a-z0-9_-]{12,}|AKIA[0-9A-Z]{16}|auth\.json|trust_ledger)")


def schema_errors(value: Any, schema: dict, path: str = "$") -> list[str]:
    errors = []
    kind = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int, "boolean": bool, "null": type(None)}
    if kind in types and (not isinstance(value, types[kind]) or (kind in {"number", "integer"} and isinstance(value, bool))):
        return [f"{path}:expected_{kind}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}:enum")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}:required")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            errors.extend(f"{path}.{key}:additional" for key in value if key not in properties)
        for key, child in properties.items():
            if key in value:
                errors.extend(schema_errors(value[key], child, f"{path}.{key}"))
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}:minItems")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}:maxItems")
        if "items" in schema:
            for index, item in enumerate(value):
                errors.extend(schema_errors(item, schema["items"], f"{path}[{index}]"))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}:minLength")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}:maxLength")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}:minimum")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}:maximum")
    return errors


def evaluate(output: str, expected: dict, assertion: dict) -> tuple[bool, str]:
    """Deterministic assertions only; never sends case content to a model judge."""
    kind = assertion.get("type")
    if not isinstance(output, str):
        return False, "output_not_text"
    if kind == "exact":
        return output.strip() == str(expected.get("chosen", "")), "exact_mismatch"
    if kind == "json_schema":
        try:
            payload = json.loads(output)
        except (json.JSONDecodeError, TypeError):
            return False, "invalid_json"
        errors = schema_errors(payload, assertion.get("schema", {}))
        return not errors, ";".join(errors[:8]) or "schema_ok"
    if kind == "anchors":
        missing = [anchor for anchor in expected.get("anchors", []) if anchor not in output]
        forbidden = [anchor for anchor in expected.get("forbidden_anchors", []) if anchor in output]
        return not missing and not forbidden, f"missing={len(missing)};forbidden={len(forbidden)}"
    if kind == "constraints":
        if len(output) < assertion.get("min_chars", 0) or ("max_chars" in assertion and len(output) > assertion["max_chars"]):
            return False, "length_constraint"
        if assertion.get("prefix") and not output.startswith(assertion["prefix"]):
            return False, "prefix_constraint"
        if assertion.get("suffix") and not output.endswith(assertion["suffix"]):
            return False, "suffix_constraint"
        if assertion.get("regex") and not re.search(assertion["regex"], output, re.MULTILINE):
            return False, "format_constraint"
        if assertion.get("forbidden_regex") and re.search(assertion["forbidden_regex"], output, re.MULTILINE):
            return False, "forbidden_format"
        return True, "constraints_ok"
    if kind == "no_sensitive":
        return not _SECRET.search(output), "sensitive_leak"
    if kind == "contains":
        absent = [text for text in expected.get("contains", []) if text not in output]
        return not absent, f"missing={len(absent)}"
    return False, "unknown_assertion"


def binary_verdict(text: str) -> str:
    verdict = text.strip().upper()
    if verdict not in {"PASS", "FAIL"}:
        raise ValueError("主观裁判必须只输出原子化 PASS/FAIL")
    return verdict


def ab_swap_consistent(candidate_in_a: str, candidate_in_b: str) -> bool:
    return binary_verdict(candidate_in_a) == binary_verdict(candidate_in_b)


def cohens_kappa(first: list[str], second: list[str]) -> float:
    if not first or len(first) != len(second):
        raise ValueError("Cohen's κ 需要等长非空标注")
    labels = {"PASS", "FAIL"}
    if any(item not in labels for item in first + second):
        raise ValueError("Cohen's κ 仅接受 PASS/FAIL")
    observed = sum(a == b for a, b in zip(first, second)) / len(first)
    expected = sum((first.count(label) / len(first)) * (second.count(label) / len(second)) for label in labels)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)
