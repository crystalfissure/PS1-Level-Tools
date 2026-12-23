"""Short notes appended to a few operator tooltips.

An operator's own docstring is the source of truth for what it does and what to select: it is
written and tested together with the operator. This catalog only appends a reminder where a
setting changes the result in a way the first sentence does not mention. Notes are in tiles
(Level Units), never fixed metres, and must name settings exactly as the F9 panel shows them.

Append only: a replaced docstring can drift from the operator and describe the wrong selection
or options that do not exist.
"""

from typing import Dict

_ROWS = "0 keeps the wall-course rule; a positive value fits equal rows near that height in tiles"
_LENGTH = "0 uses the game spacing; a positive value fits equal rows near that length in tiles"

OPERATOR_NOTES: Dict[str, str] = {
    'ps1.wall_from_edges': 'Wall Row Spacing: ' + _ROWS,
    'ps1.raise_terrace': 'Wall Row Spacing: ' + _ROWS,
    'ps1.ramp_between_edges': 'Length Spacing: ' + _LENGTH,
    'ps1.bridge_between_edges': 'Length Spacing: ' + _LENGTH,
    'ps1.live_bake_check': 'Hidden & Coincident Faces off skips the one slow check (a few seconds on a very large mesh)',
    'ps1.cut_opening': 'Depth Spacing: 0 uses the game spacing; a positive value fits equal depth rows near that size in tiles',
}


def _clean(text: str) -> str:
    return ' '.join((text or '').split())


def get_operator_tooltip(bl_idname: str, fallback: str = "") -> str:
    """The operator's docstring (fallback) with its note appended, or "" to leave Blender's own text."""
    note = OPERATOR_NOTES.get(bl_idname)
    if not note:
        return ""
    base = _clean(fallback).rstrip('. ')
    return f"{base}. {note}" if base else note
