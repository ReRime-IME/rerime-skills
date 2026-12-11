"""Checks a habits file against the copied v1 manifest schema and the format note's rules.

A JSON Schema (draft 2020-12) validator for the keywords that schema uses; a schema keyword
it does not know is an error, so a later schema cannot rely on a rule this check skips.
Standard library only.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

SCHEMA = Path(__file__).resolve().parent / "rerime" / "rerime-habits-manifest-v1.schema.json"
KEYWORDS = {"$schema", "$id", "title", "description", "type", "required", "additionalProperties", "properties",
            "const", "enum", "$ref", "$defs", "items", "minItems", "maxItems", "uniqueItems", "minLength",
            "maxLength", "pattern", "minimum", "maximum", "allOf", "if", "then", "not"}


def load_schema() -> dict:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    _keywords(schema, "#")
    return schema


def _keywords(node, where):
    if isinstance(node, dict):
        if not (where.endswith("/properties") or where.endswith("/$defs")):
            unknown = set(node) - KEYWORDS
            if unknown:
                raise ValueError(f"schema keyword(s) this check does not implement at {where}: {sorted(unknown)}")
        for key, value in node.items():
            _keywords(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _keywords(value, f"{where}/{index}")


def _type_ok(value, name) -> bool:
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "null":
        return value is None
    if name == "string":
        return isinstance(value, str)
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    raise ValueError(f"type {name}")


def _same(a, b) -> bool:
    return a == b and type(a) is type(b)


def errors(value, schema: dict, root: dict | None = None, where: str = "$") -> list[str]:
    root = root or schema
    found: list[str] = []
    if "$ref" in schema:
        target = root
        for part in schema["$ref"][2:].split("/"):
            target = target[part]
        found += errors(value, target, root, where)
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, name) for name in names):
            return found + [f"{where}: wrong type"]
    if "const" in schema and not _same(value, schema["const"]):
        found.append(f"{where}: not {schema['const']!r}")
    if "enum" in schema and not any(_same(value, item) for item in schema["enum"]):
        found.append(f"{where}: {value!r} not allowed")
    if isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10 ** 9):
            found.append(f"{where}: length")
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            found.append(f"{where}: {value!r} does not match")
    if isinstance(value, int) and not isinstance(value, bool):
        if not schema.get("minimum", -10 ** 18) <= value <= schema.get("maximum", 10 ** 18):
            found.append(f"{where}: out of range")
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", 10 ** 9):
            found.append(f"{where}: item count")
        if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            found.append(f"{where}: repeated items")
        if "items" in schema:
            for index, item in enumerate(value):
                found += errors(item, schema["items"], root, f"{where}[{index}]")
    if isinstance(value, dict):
        found += [f"{where}: missing {key}" for key in schema.get("required", []) if key not in value]
        properties = schema.get("properties", {})
        for key, item in value.items():
            if key in properties:
                found += errors(item, properties[key], root, f"{where}.{key}")
            elif schema.get("additionalProperties") is False:
                found.append(f"{where}: unknown {key}")
    for part in schema.get("allOf", []):
        found += errors(value, part, root, where)
    if "if" in schema and not errors(value, schema["if"], root, where) and "then" in schema:
        found += errors(value, schema["then"], root, where)
    if "not" in schema and not errors(value, schema["not"], root, where):
        found.append(f"{where}: forbidden form")
    return found


def check_habits_file(data: bytes, schema: dict | None = None) -> tuple[dict, dict[str, bytes], list[str]]:
    """(manifest, payload by path, problems) of a *.rerimehabits file."""
    schema = schema or load_schema()
    problems: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        for info in infos:
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                problems.append(f"{info.filename}: compression method {info.compress_type}")
            if info.flag_bits & 0x1:
                problems.append(f"{info.filename}: encrypted")
        members = [(info.filename, archive.read(info)) for info in infos]
    if not members or members[0][0] != "manifest.json":
        return {}, {}, ["manifest.json is not the first member"]
    manifest = json.loads(members[0][1].decode("utf-8"))
    problems += errors(manifest, schema)
    payload = dict(members[1:])
    if len(payload) != len(members) - 1:
        problems.append("a member name repeats")
    listed = [entry["path"] for entry in manifest.get("files", [])]
    if sorted(listed) != sorted(payload) or len(set(listed)) != len(listed):
        problems.append("files[] and the payload members differ")
    ids = {installation["installation_id"] for installation in manifest.get("installations", [])}
    for entry in manifest.get("files", []):
        body = payload.get(entry["path"])
        if body is None:
            continue
        if len(body) != entry["size"] or hashlib.sha256(body).hexdigest() != entry["sha256"]:
            problems.append(f"{entry['path']}: size or SHA-256 differs")
        if entry["installation_id"] not in ids:
            problems.append(f"{entry['path']}: unknown installation")
        if body.startswith(b"\xef\xbb\xbf") or b"\r" in body:
            problems.append(f"{entry['path']}: byte-order mark or carriage return")
        try:
            body.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"{entry['path']}: not UTF-8")
    for name in payload:
        if ".." in name.split("/") or name.count("/") != 1:
            problems.append(f"{name}: not a flat payload path")
    return manifest, payload, problems
