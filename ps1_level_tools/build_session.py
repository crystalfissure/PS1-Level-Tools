# SPDX-License-Identifier: GPL-3.0-or-later
"""Roll back an unsuccessful Rooms & Walls build without touching earlier work."""
import functools

import bpy


POOLS = ('objects', 'collections', 'meshes', 'curves', 'materials', 'node_groups', 'textures', 'images')


def _layers(layer):
    yield layer
    for child in layer.children:
        yield from _layers(child)


class BuildSession:
    """Own only datablocks created by this synchronous build.

    Existing meshes/materials are never replaced. On cancellation or an exception,
    remove new objects and unused new data, then restore visibility and selection.
    A successful build keeps the builder's selection and collection visibility.
    The cursor is restored on either outcome.
    """

    def __init__(self, context):
        self.context = context
        self.committed = False
        self.before = {name: set(getattr(bpy.data, name)) for name in POOLS}
        self.texts = set(bpy.data.texts)
        self.cursor = context.scene.cursor.location.copy()
        self.active = context.view_layer.objects.active
        self.mode = self.active.mode if self.active is not None else 'OBJECT'
        self.objects = {ob: (ob.hide_viewport, ob.hide_render, ob.hide_get(), ob.select_get())
                        for ob in context.view_layer.objects}
        self.collections = {c: (c.hide_viewport, c.hide_render) for c in bpy.data.collections}
        self.layers = [(layer, layer.hide_viewport) for layer in _layers(context.view_layer.layer_collection)]

    def __enter__(self):
        return self

    def commit(self):
        self.committed = True

    def _rollback(self):
        # Created objects may be active in Edit Mode. Leave it before removing them,
        # then restore the original editing session after restoring the selection.
        if self.context.object is not None and self.context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for name in ('objects', 'collections'):
            pool = getattr(bpy.data, name)
            for block in set(pool) - self.before[name]:
                pool.remove(block, do_unlink=True)
        # A scene's own properties may hold what the build made, which keeps it alive: the atlas stage's
        # settings group ('PS1 Atlas Tiles', and the text recording which scene owns it) is made by the first live
        # piece built in a scene. Those references go with the build, so the group is removed below.
        made = set().union(*(set(getattr(bpy.data, name)) - self.before[name] for name in POOLS[2:]),
                           set(bpy.data.texts) - self.texts)
        for scene in bpy.data.scenes:
            for key in [k for k in scene.keys() if isinstance(scene.get(k), bpy.types.ID) and scene.get(k) in made]:
                del scene[key]
        for text in set(bpy.data.texts) - self.texts:
            if text.users == 0:
                bpy.data.texts.remove(text)
        # Meshes reference materials; materials reference node groups/images.
        # Repeat for dependencies released during the preceding pass.
        for _ in range(len(POOLS)):
            removed = False
            for name in POOLS[2:]:
                pool = getattr(bpy.data, name)
                for block in set(pool) - self.before[name]:
                    if block.users == 0:
                        pool.remove(block)
                        removed = True
            if not removed:
                break
        for collection, state in self.collections.items():
            collection.hide_viewport, collection.hide_render = state
        for layer, hidden in self.layers:
            layer.hide_viewport = hidden
        for ob, (hidden, render, local_hidden, selected) in self.objects.items():
            ob.hide_viewport, ob.hide_render = hidden, render
            ob.hide_set(local_hidden)
            ob.select_set(selected)
        self.context.view_layer.objects.active = self.active
        if self.mode != 'OBJECT' and self.active is not None:
            bpy.ops.object.mode_set(mode=self.mode)

    def __exit__(self, exc_type, exc, traceback):
        try:
            if exc_type is not None or not self.committed:
                self._rollback()
        finally:
            self.context.scene.cursor.location = self.cursor
        return False


def guarded_build(execute):
    """Snapshot before an operator changes mode or reveals a rebuild's hidden sources."""
    @functools.wraps(execute)
    def run(self, context):
        with BuildSession(context) as session:
            result = execute(self, context)
            if result == {'FINISHED'}:
                session.commit()
            return result
    return run
