# SPDX-License-Identifier: GPL-3.0-or-later
"""Copies made with Shift+D or Alt+D become independent pieces.

Blender copies custom properties with an object, so a duplicate starts life with the same
starter id, piece id and source id as the object it was copied from. Version navigation,
correction exports and "outputs of this guide" all look those ids up, so two objects sharing
one id get mixed up (Show Previous Version on a copy could hide the copy and select the
original).

No handlers or timers: PS1 operators call fix_copies() before they read ids. For each id, the
object whose name matches the name recorded when the id was issued keeps it; the others are
copies and get fresh ids and no version history.
"""
import re
import uuid

import bpy

# id property -> owner-name property recorded beside it
KEYS = {
    'ps1_starter_uid': 'ps1_starter_uid_owner',
    'ps1_piece_id': 'ps1_piece_id_owner',
    'ps1_uid': 'ps1_uid_owner',
    'ps1_workshop_id': 'ps1_workshop_id_owner',     # Mesh Workshop saved versions (2.9)
}
HISTORY = ('ps1_starter_previous_uid', 'ps1_starter_previous_name', 'ps1_starter_next_uid', 'ps1_previous_piece')
_SUFFIX = re.compile(r'^(.*?)(?:\.(\d{3,}))?$')


def claim(ob, key):
    """Record that ob owns its current value of key (call when the id is issued)."""
    if ob is not None and key in KEYS and ob.get(key):
        ob[KEYS[key]] = ob.name


def _original_rank(ob, owner):
    """Lower is more likely the original: owner name first, then the lowest .001 suffix."""
    if owner is not None and ob.name == owner:
        return (0, 0, ob.name)
    base, num = _SUFFIX.match(ob.name).groups()
    return (1, int(num) if num else 0, ob.name)


def _fresh(key):
    return uuid.uuid4().hex if key != 'ps1_piece_id' else str(uuid.uuid4())


def fix_copies(objects=None):
    """Give every duplicated object its own ids. Returns the objects that were changed."""
    objects = list(bpy.data.objects if objects is None else objects)
    changed = []
    for key, owner_key in KEYS.items():
        groups = {}
        for ob in objects:
            if ob.library is not None or ob.override_library is not None:
                continue
            value = ob.get(key)
            if value:
                groups.setdefault(value, []).append(ob)
        for value, obs in groups.items():
            if len(obs) == 1:
                ob = obs[0]
                if ob.get(owner_key) != ob.name:
                    ob[owner_key] = ob.name          # renamed, or an older file: refresh
                continue
            owners = {ob.get(owner_key) for ob in obs} - {None}
            owner = owners.pop() if len(owners) == 1 else None
            keep = min(obs, key=lambda o: _original_rank(o, owner))
            keep[owner_key] = keep.name
            for ob in obs:
                if ob is keep:
                    continue
                ob[key] = _fresh(key)
                ob[owner_key] = ob.name
                ob['ps1_copied_from_' + key.replace('ps1_', '')] = value
                if key == 'ps1_starter_uid':
                    for h in HISTORY:
                        if h in ob:
                            del ob[h]
                elif key == 'ps1_piece_id':
                    if 'ps1_previous_piece' in ob:
                        del ob['ps1_previous_piece']
                elif key == 'ps1_workshop_id':
                    # a duplicate is its own mesh: it does not step to the original's versions
                    for attr in ('ps1_workshop_previous', 'ps1_workshop_next'):
                        if hasattr(ob, attr):
                            setattr(ob, attr, None)
                changed.append(ob)
    return changed


def is_copy(ob, key='ps1_starter_uid'):
    """Read-only (safe in panels): would fix_copies() treat ob as a copy for this id?"""
    value = ob.get(key) if ob is not None else None
    if not value:
        return False
    obs = [o for o in bpy.data.objects if o.get(key) == value and o.library is None]
    if len(obs) < 2:
        return False
    owners = {o.get(KEYS[key]) for o in obs} - {None}
    owner = owners.pop() if len(owners) == 1 else None
    return min(obs, key=lambda o: _original_rank(o, owner)) is not ob
