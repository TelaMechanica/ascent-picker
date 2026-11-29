"""Host-local persistence for the VTX Picker configuration.

One JSON document under `local_settings.config_root()`, written atomically, in the
same shape as `widget_layout_store` so the two read alike. This is NOT deployment:
saving writes a file on the laptop. The hopper cells, the input binding, the bar
appearance and the acknowledgement live here; nothing here reaches a receiver.
Legacy layout.geometry is retained verbatim as historical data, never authored
here. Widget Layout owns placement. No normalized-coordinate conversion occurs.

A nickname is never stored toward RF -- the hopper holds exact BbIds (resolved
host-side from Fleet Management), per the frozen naming architecture.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import local_settings
import caddx_picker as cp

STORE_FILENAME = "ascent_picker.json"
SCHEMA = "ascent.picker.v1"


class PickerStoreError(ValueError):
    def __init__(self, code: str, message: str, evidence=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.evidence = evidence or {}


def store_path() -> Path:
    return local_settings.config_root() / STORE_FILENAME


def _read_document() -> dict | None:
    path = store_path()
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # A corrupt store is readable as an inert default so the page can open.
        # Saving refuses to overwrite bytes that cannot be preserved.
        return None


def load() -> cp.PickerConfig:
    """Return the stored config, or a safe default (inert: not acknowledged)."""
    doc = _read_document()
    if not doc or doc.get("schema") != SCHEMA:
        return cp.PickerConfig()
    try:
        return cp.PickerConfig.from_dict(doc.get("config") or {})
    except cp.PickerError:
        return cp.PickerConfig()


def save(config: cp.PickerConfig) -> dict:
    """Persist a config atomically after re-validating it by round-trip."""
    if not isinstance(config, cp.PickerConfig):
        raise PickerStoreError("NOT_A_CONFIG", "save() needs a PickerConfig")
    # Round-trip proves the whole document is constructible before it is written,
    # so a half-valid config can never land on disk.
    body = cp.PickerConfig.from_dict(config.to_dict()).to_dict()
    path = store_path()
    body["layout"].pop("geometry", None)
    previous = path.read_bytes() if path.exists() else None
    legacy = None
    if previous is not None:
        try:
            text = previous.decode("utf-8")
            old = json.loads(text, object_pairs_hook=_unique_members)
            if old.get("schema") != SCHEMA:
                raise ValueError("unknown schema")
            span = _member_span(text, ("config", "layout", "geometry"))
            if span is not None:
                legacy = text[slice(*span)]
                body["layout"]["geometry"] = json.loads(legacy)
        except (ValueError, AttributeError, TypeError, IndexError) as exc:
            raise PickerStoreError("PICKER_STORE_PRESERVED",
                "Saved Picker configuration could not be preserved; review the original file before saving.") from exc
    doc = {"schema": SCHEMA, "config": body}
    serialized = json.dumps(doc, indent=2, sort_keys=True)
    if legacy is not None:
        start, end = _member_span(serialized, ("config", "layout", "geometry"))
        serialized = serialized[:start] + legacy + serialized[end:]
    path.parent.mkdir(parents=True, exist_ok=True)
    if previous is not None:
        # Preserve the complete original bytes on the first save by this policy.
        # Never overwrite a retained historical copy on subsequent saves.
        try:
            with path.with_name("ascent_picker.before-geometry-readonly.json").open("xb") as backup:
                backup.write(previous)
        except FileExistsError:
            pass
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(serialized, encoding="utf-8")
    os.replace(tmp, path)
    return doc


def _unique_members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('ambiguous saved member')
        result[key] = value
    return result


def _member_span(text, keys):
    """Locate a JSON value without re-encoding its historical numeric spelling."""
    decoder = json.JSONDecoder()
    start = 0
    for wanted in keys:
        start += len(text[start:]) - len(text[start:].lstrip())
        if text[start:start + 1] != "{":
            raise ValueError("expected object")
        pos = start + 1
        while True:
            while text[pos].isspace():
                pos += 1
            if text[pos] == "}":
                return None
            key, pos = decoder.raw_decode(text, pos)
            while text[pos].isspace():
                pos += 1
            if text[pos] != ":":
                raise ValueError("expected member")
            pos += 1
            while text[pos].isspace():
                pos += 1
            _, end = decoder.raw_decode(text, pos)
            if key == wanted:
                start = pos
                break
            pos = end
            while text[pos].isspace():
                pos += 1
            if text[pos] == "}":
                return None
            if text[pos] != ",":
                raise ValueError("expected separator")
            pos += 1
    return start, end


def clear() -> None:
    try:
        store_path().unlink()
    except FileNotFoundError:
        pass


def selftest() -> None:
    assert store_path().name == STORE_FILENAME
    assert store_path().parent == local_settings.config_root()
