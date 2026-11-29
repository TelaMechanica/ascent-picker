"""Backend logic for the VTX Picker widget: assemble the document the UI reads,
validate+persist config, and run a slot selection. Kept out of dev_harness so it
is host-testable; the HTTP handlers are thin wrappers that inject the fleet
source and the device adapter.

The cell dropdowns are populated from Fleet Management (nicknamed aircraft VTXs);
the operator picks a nickname, but only the exact BbId is ever stored or sent to
the picker/RF layer (frozen naming architecture).
"""
from __future__ import annotations

import caddx_picker as cp
import picker_store


def fleet_options(nick_entries) -> list[dict]:
    """Aircraft VTXs from Fleet Management as {bb_id, nickname}, for the dropdowns.

    `nick_entries` is the host nickname store's entries; each has a bb_id, a
    nickname and an identity kind. Only aircraft/VTX identities can be a picker
    target, so receiver-kind entries are withheld (never deploy; naming arch).
    """
    out = []
    for e in nick_entries or []:
        kind = (e.get("kind") or e.get("identity") or "").lower()
        if kind and "receiver" in kind:
            continue
        bb = e.get("bb_id") or e.get("mac")
        nick = e.get("nickname") or e.get("name")
        if not bb or not nick:
            continue
        try:
            bb = cp.normalize_bb_id(bb)
        except cp.PickerError:
            continue
        out.append({"bb_id": bb, "nickname": nick})
    out.sort(key=lambda o: o["nickname"].lower())
    return out


def build_document(*, config: cp.PickerConfig, candidates, fleet_entries,
                   picker_present: bool, picker_path: str | None = None,
                   linked_peer: str | None = None) -> dict:
    """The GET /api/picker payload: config, dropdown options, and live status."""
    cand = []
    for c in (candidates or []):
        try:
            cand.append(cp.normalize_bb_id(c))
        except cp.PickerError:
            continue
    options = fleet_options(fleet_entries)
    nick_by_bb = {o["bb_id"]: o["nickname"] for o in options}
    # Decorate each bar cell with its nickname for display. The number of cells
    # is the bar layout's, not the hopper length -- a hopper may hold more BbIds
    # than the bar currently shows (the extras persist but are not drawn).
    cells = []
    for i in range(config.layout.cells):
        bb = config.hopper.bbid_at(i)
        cells.append({"slot": i, "bb_id": bb,
                      "nickname": nick_by_bb.get(bb) if bb else None,
                      "icon": config.icon_at(i),
                      "is_candidate": bb in cand if bb else None})
    refusals = config.hopper.validate_against(cand) if cand else []
    return {
        "schema": picker_store.SCHEMA,
        "acknowledged": config.acknowledged,
        "config": config.to_dict(),
        "cells": cells,
        "fleet_options": options,
        "candidates": cand,
        "hopper_refusals": refusals,
        "icon_style": config.layout.icon_style,
        "icon_styles": ICON_STYLES,
        "icon_tokens": ICON_TOKENS,
        "status": {
            "picker_present": bool(picker_present),
            "picker_path": picker_path,
            "linked_peer": linked_peer,
            "park_enabled": config.park_enabled,
            "ground_only": config.ground_only,
        },
    }


# The glyph art styles the on-unit renderer carries (baked from picker_icons.zip),
# plus the built-in vector set. Previews are host web assets for the style picker.
ICON_STYLES = [
    {"name": "vector",     "label": "VECTOR (BUILT-IN)", "preview": None},
    {"name": "sadgirl",    "label": "SADGIRL",    "preview": "assets/picker_icons/sadgirl_preview.png"},
    {"name": "industrial", "label": "INDUSTRIAL", "preview": "assets/picker_icons/industrial_preview.png"},
    {"name": "cyberpunk",  "label": "CYBERPUNK",  "preview": "assets/picker_icons/cyberpunk_preview.png"},
    {"name": "military",   "label": "MILITARY",   "preview": "assets/picker_icons/military_preview.png"},
]
ICON_TOKENS = ["eye", "skull", "bomb", "target", "bolt", "link", "star", "drone"]




def validate_and_save(doc: dict, *, candidates=None, persist=True) -> cp.PickerConfig:
    """Parse a config document, reject an over-provisioned hopper, persist it."""
    if not isinstance(doc, dict):
        raise cp.PickerError("CONFIG_NOT_OBJECT", "config must be an object")
    # Placement in this old schema is read-only compatibility data. Ignore
    # submitted geometry; the store preserves the original token independently.
    doc = dict(doc)
    doc['layout'] = dict(doc.get('layout') or {})
    doc['layout'].pop('geometry', None)
    config = cp.PickerConfig.from_dict(doc)
    if candidates is not None:
        cand = {cp.normalize_bb_id(c) for c in candidates}
        refusals = config.hopper.validate_against(cand)
        if refusals:
            raise cp.PickerError(
                "HOPPER_NOT_IN_CANDIDATES",
                "one or more cells name a BbId the receiver cannot acquire",
                {"refusals": refusals})
    if persist:
        picker_store.save(config)
    return config




