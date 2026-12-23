# SPDX-License-Identifier: GPL-3.0-or-later
"""A counter that moves on whenever the scene may have changed, for readings a redraw would otherwise repeat.

The sidebar and the drag handles draw many times a second while nothing changes: each redraw re-read the same
evaluated mesh, scanned every object for a source id, or re-checked a node group input by input. Those readings
are now kept, each under the generation it was taken in, and taken afresh once the generation moves on. It moves
on after every depsgraph update (any edit, an undo or redo, a frame change, a file opening), and when a caller
says it changed something itself (`bump`), so a drag that writes a value reads the new one at its next step.

Only drawing and polls use what is kept: an operator reads the file as it stands."""
import bpy
from bpy.app.handlers import persistent

_generation = [0]
_kept = {}
_kept_generation = [None]


def generation():
    """The current generation: equal numbers mean nothing has been seen to change in between."""
    return _generation[0]


def bump():
    """Something changed that the next reading must see."""
    _generation[0] += 1


def kept(key, compute):
    """compute(), worked out once per generation for `key` (hashable, naming what it reads, e.g. a datablock's
    as_pointer()). For plain values only (numbers, strings, tuples of them): never a Blender struct, which could
    outlive what it points to."""
    if _kept_generation[0] != _generation[0]:
        _kept.clear()
        _kept_generation[0] = _generation[0]
    try:
        return _kept[key]
    except KeyError:
        value = _kept[key] = compute()
        return value
    except TypeError:           # an unhashable key (an odd custom property in it): nothing to keep it under
        return compute()


def group_key(ng):
    """A node group as a check of its nodes is kept under (with kept): the group and its size, so a node, link or
    input added or removed counts as a change even before the scene updates."""
    return ('group', ng.as_pointer(), len(ng.nodes), len(ng.links), len(ng.interface.items_tree),
            len(bpy.data.node_groups))


@persistent
def _changed(*_args):
    _generation[0] += 1


HANDLERS = ('depsgraph_update_post', 'undo_post', 'redo_post', 'frame_change_post', 'load_post')


def register():
    for name in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if _changed not in handlers:
            handlers.append(_changed)
    bump()


def unregister():
    for name in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        while _changed in handlers:
            handlers.remove(_changed)
    _kept.clear()
    bump()
