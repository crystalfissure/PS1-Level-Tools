# SPDX-License-Identifier: GPL-3.0-or-later
"""The sources of baked pieces: what Edit Source and the rebuilds find for an output, and Edit Cave Spine."""
import bpy
from . import contract
from .core_mesh import _activate, _scale_problem, _to_object_mode


# ---------------------------------------------------------------------------
# Sources of baked pieces (Edit Source, rebuilds)
# ---------------------------------------------------------------------------

def _source_name(ob):
    return (ob.get("ps1_cave_source") or ob.get("ps1_source") or "") if ob is not None else ""


def _all_sources(ob, write=True):
    """What ob was built from. write=False for drawing and polls (contract._resolve)."""
    if ob is None:
        return []
    srcs = contract.recorded_sources(ob, write)
    # Older cave outputs only stored a source name. Once stable source identity
    # metadata exists, an unresolved source must stay unresolved: another object
    # may have taken the old name since the original was deleted.
    has_recorded_identity = 'ps1_sources' in ob or 'ps1_source_uids' in ob
    if not srcs and not has_recorded_identity and bpy.data.objects.get(_source_name(ob)) is not None:
        srcs = [bpy.data.objects[_source_name(ob)]]
    return srcs


def _source_for(op, context):
    """(source, previous output, error). For tools whose own output can never be their input
    (caves, mountains, steps along a curve): when the active object is an earlier output, this
    is a rebuild - its recorded source is revealed and used, and the output retired afterwards.
    Also reports (as a warning) a scaled source and refuses a zero-scale one."""
    act = context.active_object
    prev = act if contract.is_output_of(act, op) else None
    if prev is None:
        src = act
    else:
        err = contract.source_problem(context, prev)
        if err:
            return None, prev, err
        srcs = contract.recorded_sources(prev)
        if not srcs:
            return None, prev, ("This piece has no record of what it was built from, so it can't be rebuilt. "
                                "Select its source curve or mesh and run the tool again")
        contract.reveal(srcs)
        _activate(context, srcs[0])
        src = srcs[0]
    if src is not None:
        err, warn = _scale_problem(src)
        if err:
            return None, prev, err
        if warn:
            op.report({'WARNING'}, warn)
    return src, prev, None


class PS1_OT_cave_edit_spine(bpy.types.Operator):
    """Hide this baked object and bring back the curve (or, in an older file, the spine) it was built from"""
    bl_idname = "ps1.cave_edit_spine"
    bl_label = "Edit Source"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if _all_sources(context.active_object, write=False):
            return True
        cls.poll_message_set('Select a baked piece that was built from a curve or mesh (a cave, mountain, path...); '
                             'this one has no source to go back to')
        return False

    def execute(self, context):
        from .getting_started import _reveal_object, _why_unseen, source_guides
        _to_object_mode(context)
        baked = context.active_object
        # only this scene's sources, each brought into sight before the piece is hidden: a source outside the
        # view layer (its collection unticked in the Outliner) raised an error once the piece was hidden, and the
        # level vanished; a Full Copy scene's piece found the first scene's guides (source_guides finds its own)
        srcs = [o for o in _all_sources(baked) if context.scene.objects.get(o.name) == o] or source_guides(context,
                                                                                                         baked)
        if not srcs:
            self.report({'WARNING'}, f"What '{baked.name}' was built from is not in this scene (deleted, or in another "
                                     "scene), so nothing was hidden. Change it with its settings and Rebuild from "
                                     "Recipe (Object Details & Recipes)")
            return {'CANCELLED'}
        unseen = [o for o in srcs if not _reveal_object(context, o)]
        if unseen:
            self.report({'WARNING'}, f"{_why_unseen(context, unseen[0])}. Nothing was hidden")
            return {'CANCELLED'}
        contract.reveal(srcs)
        contract.retire(baked)
        for o in context.selected_objects:
            o.select_set(False)
        for o in srcs:
            o.select_set(True)
        context.view_layer.objects.active = srcs[0]
        self.report({'INFO'}, "Source shown. Change it, then select the old output and Rebuild from Recipe - "
                              "or run the tool again")
        return {'FINISHED'}
