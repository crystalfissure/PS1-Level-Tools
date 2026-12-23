# SPDX-License-Identifier: GPL-3.0-or-later
"""Finishing tools: Cap Openings, Snap to Lattice, Tint shading (Vertex Shade) and Clean Up."""
import math
import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from .core_mesh import (_to_object_mode, _tri_count, ensure_preview_material, lattice_for_all, snap_mesh_to_lattice,
                        write_vertex_colours)
from .core_settings import quantum, settings, tile_size
from . import edit_common as E
from .quad_caps import _loop_normal, _orient_cap, cap_boundary_loops, loops_for_capping


# ---------------------------------------------------------------------------
# Finish: caps, lattice snap, Tint shading, cleanup
# ---------------------------------------------------------------------------

def linked_from_another_file(o):
    """Why the Finish tools leave a mesh alone, or '': its mesh is linked from another file (File > Link), so a change
    to it would be lost when this file is next opened (Cap Openings and PS1 Cleanup changed it until then, and
    Snap to Lattice reported moves it never made)."""
    if o.data is not None and not o.data.is_editable:
        return (f"{o.name}: its mesh is linked from another file, so a change to it would not be saved; skipped. "
                "Make it local (Object > Relations > Make Local) to change it")
    return ''


class PS1_OT_cap_openings(bpy.types.Operator):
    """Fill holes with a quad grid instead of a triangle fan (no centre pole).
Edit Mode: the selected open loops. Object Mode: every flat, horizontal hole on the selected meshes. A cap that
would leave a Check Level Mesh fault is not kept (in Edit Mode the hole's own triangles joined into quads are tried
first); the report says which and where"""
    bl_idname = "ps1.cap_openings"
    bl_label = "Cap Openings (Quad Grid)"
    bl_options = {'REGISTER', 'UNDO'}

    max_verts: IntProperty(name="Max Loop Size", default=64, min=3, max=4096,
                           description="Object Mode skips holes with more edges than this (level rims, big openings)")
    undersides: BoolProperty(name="Undersides Too", default=False,
                             description="Object Mode: also cap holes facing down. Off, because the underside of "
                                         "something standing on the ground is a hidden face")

    @classmethod
    def poll(cls, context):
        if any(o.type == 'MESH' for o in context.selected_objects) or (
                context.active_object is not None and context.active_object.type == 'MESH'):
            return True
        cls.poll_message_set('Select a mesh: in Object Mode it caps flat holes, in Edit Mode the open loops you select')
        return False

    def execute(self, context):
        ob = context.active_object
        if ob is not None and ob.type == 'MESH' and ob.mode == 'EDIT':
            return self._edit(context)
        return self._objects(context)

    @E.guarded
    def _edit(self, context):
        # through the builders' guard (a failure puts the mesh back); the caps' own check is the result check, from
        # the guard's snapshot, so a clean cap costs one copy and one count
        ob, bm = E.begin(context)
        sel = {e for e in bm.edges if e.select}
        loops = loops_for_capping(bm, sel, ob.matrix_world, 100000, horizontal_only=False)
        check = CapCheck(context, ob, bm, before=getattr(self, '_ps1_snap', None))
        try:
            made = []
            _capped, odd = cap_boundary_loops(bm, loops, made=made)
            for loop, faces in made:
                check.add(loop, faces, remake=_grid_remake(bm, loop, None))
            dropped = check.run() if made else []
            # a loop whose grid would fold (an L, a deep notch): the hole's own triangles joined into quads (no centre
            # pole) instead of no cap, checked the same way
            for cap in dropped:
                faces = _fill_loop(bm, cap.loop)
                if faces:
                    check.add(cap.loop, faces, kind='fill', remake=lambda loop=cap.loop: _fill_loop(bm, loop))
            if len(check.caps) > len(made):
                check.run()
        finally:
            check.free()
        _paint_caps(context, ob, bm, check.caps)
        bmesh.update_edit_mesh(ob.data)
        # the result as it stands: a hole is capped when its grid or its fill stands; a skipped one says why its
        # last try was taken out
        last, grid = {}, {}
        for c in check.caps:
            last[id(c.loop)] = c
            if c.kind == 'grid':
                grid[id(c.loop)] = c
        capped = sum(1 for c in last.values() if c.standing)
        held = [grid[k] for k, c in last.items() if c.standing and c.kind == 'fill' and k in grid]
        skipped = [c for c in last.values() if not c.standing]
        msg = f"Capped {capped} opening(s)"
        if held:
            msg += (f" ({len(held)} with the hole's own triangles joined into quads: a quad grid there would have "
                    f"left {E.fault_words(_keys_of(held))})")
        if not capped and not skipped and not odd:
            msg += ": select the edges all round a hole (Alt+click its rim in Edge Select, 2), then cap again"
        if skipped:
            msg += '; ' + _skipped_words(skipped)
        if odd:
            msg += f"; {odd} skipped (odd edge count - add or dissolve one vertex, then cap)"
        self.report({'INFO'} if capped and not skipped else {'WARNING'}, msg)
        return {'FINISHED'} if capped else {'CANCELLED'}

    def _objects(self, context):
        capped = odd = 0
        skipped = []
        for o in context.selected_objects:
            if o.type != 'MESH':
                continue
            if linked_from_another_file(o):
                self.report({'WARNING'}, linked_from_another_file(o))
                continue
            if o.data.users > 1:
                self.report({'WARNING'}, f"{o.name}: its mesh is shared with other objects, so it was skipped. Make it "
                                         "single-user (Object > Relations > Make Single User) to cap it")
                continue
            if o.mode == 'EDIT':
                self.report({'WARNING'}, f"{o.name}: it is in Edit Mode, so it was skipped. Tab out of Edit Mode to "
                                         "cap it with the others")
                continue
            bm = bmesh.new()
            bm.from_mesh(o.data)
            check = CapCheck(context, o, bm)
            up = None if self.undersides else o.matrix_world
            try:
                made = []
                _c, s = cap_boundary_loops(bm, loops_for_capping(bm, None, o.matrix_world, self.max_verts), up,
                                           made=made)
                for loop, faces in made:
                    check.add(loop, faces, remake=_grid_remake(bm, loop, up))
                if made:
                    check.run()
            finally:
                check.free()
            kept = sum(1 for c in check.caps if c.standing)
            capped += kept
            odd += s
            skipped += [c for c in check.caps if not c.standing]
            if kept:
                _paint_caps(context, o, bm, check.caps)
                bm.to_mesh(o.data)
                o.data.update()
            bm.free()
        msg = f"Capped {capped} hole(s)"
        if not capped and not skipped and not odd:
            msg += (": no flat, horizontal holes found within Max Loop Size. For others, select the rim in "
                    "Edit Mode and cap again")
        if skipped:
            msg += '; ' + _skipped_words(skipped)
        if odd:
            msg += f"; {odd} skipped (odd edge count - add or dissolve one vertex, then cap)"
        self.report({'INFO'} if capped and not skipped else {'WARNING'}, msg)
        return {'FINISHED'} if capped else {'CANCELLED'}


def _grid_remake(bm, loop, up):
    """Make a loop's quad grid again (the same faces: the grid comes from the loop alone)."""
    def remake():
        made = []
        cap_boundary_loops(bm, [loop], up, made=made)
        return made[0][1] if made else []
    return remake


def _keys_of(caps):
    return [k for k in E.GEOMETRY_CHECKS if any(k in c.faults for c in caps)]


def _skipped_words(caps):
    """'skipped K that would leave <faults> (largest at x, y, z)' for caps taken out again."""
    caps = list(caps)
    pick = max(range(len(caps)), key=lambda i: caps[i].area)
    where = caps[pick].centre
    return (f"skipped {len(caps)} that would leave {E.fault_words(_keys_of(caps))} (largest at "
            f"{where.x:.2f}, {where.y:.2f}, {where.z:.2f}; fill it by hand, or select its rim and Quad Fill)")


def _fill_loop(bm, loop):
    """The loop's own triangles (Blender's scanline fill, beauty-turned: no centre pole), joined into quads where
    they read as one surface; [] when the loop gives no fill."""
    edges = [E.edge_between(a, loop[(i + 1) % len(loop)]) for i, a in enumerate(loop)]
    if any(e is None for e in edges):
        return []
    try:
        tris = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=edges,
                                       normal=_loop_normal(loop))['geom']
    except (ValueError, RuntimeError):
        return []
    tris = [f for f in tris if isinstance(f, bmesh.types.BMFace)]
    if not tris:
        return []
    quads, left = E.join_tris(bm, tris)
    faces = [f for f in dict.fromkeys(quads + left) if f.is_valid]
    _orient_cap(bm, faces, loop)
    return faces


def _rim_face(cap, role):
    """The face round a cap with the material and role most of its rim has (the first met, on a tie)."""
    own = set(cap.faces)
    count, first = {}, {}
    for i, a in enumerate(cap.loop):
        edge = E.edge_between(a, cap.loop[(i + 1) % len(cap.loop)])
        for f in (edge.link_faces if edge is not None else ()):
            if f not in own:
                key = (f.material_index, f[role] if role is not None else None)
                count[key] = count.get(key, 0) + 1
                first.setdefault(key, f)
    return first[max(count, key=count.get)] if count else None


def _paint_caps(context, ob, bm, caps):
    """Give the faces of the caps standing what a builder's new faces get (edit_common.Paint): the material and role
    most of the rim has, a neutral Tint, UVs one unit per tile laid square on to the cap, and on an atlas material a
    whole tile. Made bare, a cap read as grass on the first material, its Tint double-bright and every UV at 0, 0 (one
    texel of the atlas stretched over it). No layer is added for them but the UVs an atlas tile needs."""
    st = context.scene.ps1_settings
    attr = ob.get('ps1_spline_colour_attr', st.colour_attr)
    c = 0.5 if ob.get('ps1_spline_encoding', st.encoding) == 'PS1' else 1.0
    loop_col = bm.loops.layers.float_color.get(attr) or bm.loops.layers.color.get(attr)
    vert_col = None if loop_col else (bm.verts.layers.float_color.get(attr) or bm.verts.layers.color.get(attr))
    role = bm.faces.layers.int.get('ps1_surface_role')
    uv = bm.loops.layers.uv.active
    try:
        tile = E.tile_of(context, ob)
    except E.Refuse:
        tile = tile_size(context)
    M = ob.matrix_world
    nm = E.normal_matrix(M)
    painted = []
    for cap in caps:
        if not cap.standing:
            continue
        rim = _rim_face(cap, role)
        facing = Vector()
        for f in cap.faces:
            if rim is not None:
                f.material_index = rim.material_index
                if role is not None:
                    f[role] = rim[role]
            if loop_col is not None:
                for loop in f.loops:
                    loop[loop_col] = (c, c, c, 1.0)
            f.normal_update()
            facing += f.normal * f.calc_area()
        if vert_col is not None:
            for v in cap.new_verts:         # the rim's colours stay: they belong to the faces round it too
                v[vert_col] = (c, c, c, 1.0)
        if uv is not None:
            # one projection for the whole cap, so its faces' UVs meet
            n = nm @ facing
            ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
            for f in cap.faces:
                for loop in f.loops:
                    p = M @ loop.vert.co
                    x, y = (p.x, p.y) if az >= max(ax, ay) else (p.y, p.z) if ax >= ay else (p.x, p.z)
                    loop[uv].uv = (x / tile, y / tile)
        painted += cap.faces
    E.tile_faces_on_atlas(context, ob, bm, painted)


class _Cap:
    """One hole's cap as Cap Openings made it: its loop, faces, how it was made, and why it was taken out."""

    def __init__(self, loop, faces, kind, matrix, remake):
        self.loop, self.kind, self.matrix, self.remake = loop, kind, matrix, remake
        self.standing, self.faults, self.score = True, set(), 0
        self.centre = sum((matrix @ v.co for v in loop), Vector()) / len(loop)
        self.set_faces(faces)

    def set_faces(self, faces):
        matrix = self.matrix
        self.faces = list(faces)
        rim = set(self.loop)
        self.new_verts = {v for f in self.faces for v in f.verts if v not in rim}
        ring = {frozenset((a, self.loop[(i + 1) % len(self.loop)])) for i, a in enumerate(self.loop)}
        self.new_edges = {e for f in self.faces for e in f.edges if frozenset(e.verts) not in ring}
        pts = [matrix @ v.co for f in self.faces for v in f.verts]
        self.lo = Vector([min(p[i] for p in pts) for i in range(3)])
        self.hi = Vector([max(p[i] for p in pts) for i in range(3)])
        self.area = 0.0
        for f in self.faces:
            w = [matrix @ v.co for v in f.verts]
            for i in range(1, len(w) - 1):
                self.area += (w[i] - w[0]).cross(w[i + 1] - w[0]).length / 2

    def gap(self, p):
        """How far a world point lies outside the cap's bounds (0 inside)."""
        return Vector([max(self.lo[i] - p[i], 0.0, p[i] - self.hi[i]) for i in range(3)]).length


class CapCheck:
    """Cap Openings' result check on one mesh. Made before the
    caps (it copies the mesh as it is, or takes the Edit Mode guard's copy). After the caps, `run` counts what Check
    Level Mesh would find, where the caps are (guard_region, as the Edit Mode builders' guard does: one count for the
    whole batch). Only when a fault was added is it traced to the caps, from the offenders of a whole audit of both
    meshes: an offender of a cap's own (its face, an edge or new vertex of it) blames that cap; a face or vertex of
    the level that the caps made an offender (a box top a cap would hide) blames the cap nearest it. Those caps are
    taken out and the rest counted again. A cap can be blamed for its neighbour's fault (two caps through each
    other, a tie at the bounds), so each cap taken out is then made again on its own, least blamed first, and kept
    when the count stays clean."""

    def __init__(self, context, ob, bm, before=None):
        from . import mesh_workshop
        self.context, self.ob, self.bm = context, ob, bm
        self.matrix = ob.matrix_world.copy()
        self.tile = mesh_workshop._guard_tile_roles(context, ob)[0]
        self._own = before is None
        self.before = bm.copy() if before is None else before   # same element order as bm now
        self.caps, self._of_face, self._before_audit, self.old = [], {}, None, None

    def free(self):
        if self.before is not None and self._own:
            self.before.free()
        self.before = None

    def add(self, loop, faces, kind='grid', remake=None):
        cap = _Cap(loop, faces, kind, self.matrix, remake)
        self.caps.append(cap)
        for f in cap.faces:
            self._of_face[f] = cap
        return cap

    def _audit(self, bm):
        from . import mesh_audit, mesh_workshop
        return mesh_audit.audit(bm, self.tile, matrix=self.matrix, skip=mesh_workshop._water_faces(self.ob, bm),
                                hidden=True)

    def _added(self, seen=None):
        """The checks whose counts the caps standing now raise."""
        from . import guard_region, mesh_workshop
        keys = E.GEOMETRY_CHECKS

        def whole(m, skip):
            r = self._audit(m)
            if seen is not None:
                seen.append((m, r))
            return r
        b, a, _how = guard_region.counts(self.before, self.bm, self.tile, self.matrix,
                                         lambda m: mesh_workshop._water_faces(self.ob, m), keys, whole=whole)
        return [k for k in keys if a[k] > b[k]]

    def _take_out(self, caps, faults=None):
        for c in caps:
            c.standing = False
            if faults is not None:
                c.faults = set(faults[c])
            for f in c.faces:
                self._of_face.pop(f, None)
        gone = [f for c in caps for f in c.faces if f.is_valid]
        if gone:
            bmesh.ops.delete(self.bm, geom=gone, context='FACES')

    def _old_index(self):
        """The level's own elements by their index in `before`: the mesh's elements less the caps', in mesh order
        (an element keeps its place; a new one may land between them). Worked out once, when a fault is found."""
        if self.old is None:
            standing = [c for c in self.caps if c.standing]
            new = (set(self._of_face), {e for c in standing for e in c.new_edges},
                   {v for c in standing for v in c.new_verts})
            self.old = []
            for seq, skip in zip((self.bm.faces, self.bm.edges, self.bm.verts), new):
                index, n = {}, 0
                for x in seq:
                    if x not in skip:
                        index[x] = n
                        n += 1
                self.old.append(index)
        return self.old

    def run(self):
        """Take out every standing cap whose faces add a fault; returns the caps taken out (their `faults` say why)."""
        dropped = []
        last_out = False
        for _round in range(4):
            standing = [c for c in self.caps if c.standing]
            last_out = False
            if not standing:
                break
            seen = []
            added = self._added(seen)
            if not added:
                break
            self._old_index()
            if self._before_audit is None:
                self._before_audit = next((r for m, r in seen if m is self.before), None) or self._audit(self.before)
            after = next((r for m, r in seen if m is self.bm), None) or self._audit(self.bm)
            blame = self._blame(added, self._before_audit, after, standing)
            if not blame:            # nothing traced to one cap: none of them stays
                blame = {c: set(added) for c in standing}
            out = [c for c in standing if c in blame]
            self._take_out(out, blame)
            dropped += out
            last_out = True
        if last_out:
            # the last round took caps out: what is left is counted once more, and stays only if clean
            added = self._added()
            if added:
                rest = [c for c in self.caps if c.standing]
                self._take_out(rest, {c: added for c in rest})
                dropped += rest
        # a cap blamed for its neighbour's fault: made again on its own, least blamed first, kept if still clean
        for c in sorted(dropped, key=lambda c: c.score):
            faces = c.remake() if c.remake is not None else []
            if not faces:
                continue
            c.set_faces(faces)
            for f in c.faces:
                self._of_face[f] = c
            c.standing = True
            if self._added():
                self._take_out([c])
            else:
                c.faults = set()
        return [c for c in dropped if not c.standing]

    def _blame(self, added, before, after, standing):
        bm = self.bm
        seqs = {0: list(bm.faces), 1: list(bm.edges), 2: list(bm.verts)}
        blame = {}
        for key in added:
            kind = 2 if key == 'tees' else 1 if key.endswith('_edges') else 0
            was = set(before['offenders'][key])
            for j in after['offenders'][key]:
                el = seqs[kind][j]
                if self.old[kind].get(el, -1) in was:
                    continue                    # an offender before the caps too
                if kind == 0:
                    own = {self._of_face.get(el)}
                elif kind == 1 or el not in self.old[2]:
                    own = {self._of_face.get(f) for f in el.link_faces}
                else:
                    own = set()                 # a vertex of the level: on the edge of a cap near it
                own.discard(None)
                if not own:
                    p = self.matrix @ (el.calc_center_median() if kind == 0 else el.co)
                    gaps = [(c.gap(p), i) for i, c in enumerate(standing)]
                    least = min(g for g, _i in gaps)
                    own = {standing[i] for g, i in gaps if g <= least + 1e-6}
                for c in own:
                    blame.setdefault(c, set()).add(key)
                    c.score += 1 if len(own) == 1 else 0.5
        return blame


class PS1_OT_snap_lattice(bpy.types.Operator):
    """Snap the selected meshes so every vertex sits on the scene lattice (world space)"""
    bl_idname = "ps1.snap_lattice"
    bl_label = "Snap to Lattice"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if any(o.type == 'MESH' for o in context.selected_objects):
            return True
        cls.poll_message_set('Select one or more mesh objects first')
        return False

    def execute(self, context):
        _to_object_mode(context)
        q = quantum(context)
        if q <= 0:
            self.report({'ERROR'}, "Lattice is 0 in Level Units, so there is nothing to snap to. Set Lattice above 0 "
                                   "in the Level Units panel")
            return {'CANCELLED'}
        moved = snapped = 0
        users = {}
        for o in context.selected_objects:
            if o.type != 'MESH':
                continue
            if linked_from_another_file(o):
                self.report({'WARNING'}, linked_from_another_file(o))
                continue
            if any(m.show_viewport for m in o.modifiers):
                self.report({'WARNING'}, f"{o.name}: has modifiers - use 'Convert to Mesh Copies' first; skipped")
                continue
            users.setdefault(o.data, []).append(o)
        for me, obs in users.items():
            # linked duplicates share one mesh: it is snapped once, and only where it then sits on the lattice for
            # each of them (snapped for each in turn, the last one's snap moved it off the lattice for the others,
            # and the report said they had been moved onto it)
            obs.sort(key=lambda o: E.is_singular(o.matrix_world))      # one it can be snapped under first
            linked = obs
            if me.users > len(obs):
                selected = set(obs)
                linked = obs + [o for o in bpy.data.objects
                                if o.type == 'MESH' and o.data == me and o not in selected]
            if not lattice_for_all(me, [o.matrix_world for o in linked], q):
                who = (f"{linked[0].name} and {linked[1].name}" if len(linked) == 2
                       else f"{linked[0].name} and {len(linked) - 1} others")
                self.report({'WARNING'}, f"{who}: they share one mesh but do not stand whole lattice steps apart, so "
                                         "it cannot sit on the lattice for all of them; skipped. Make them single-user "
                                         "(Object > Relations > Make Single User) to snap each")
                continue
            moved += snap_mesh_to_lattice(me, obs[0].matrix_world, q)
            snapped += 1
        if not snapped:
            return {'CANCELLED'}
        self.report({'INFO'}, f"Moved {moved} vertices onto the {q:g} lattice" if moved else
                    f"Every vertex is already on the {q:g} lattice")
        return {'FINISHED'}


def _hemisphere_dirs(n):
    """Cosine-weighted directions around +Z (Fibonacci spiral)."""
    dirs = []
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(n):
        r = math.sqrt((i + 0.5) / n)
        phi = i * golden
        x, y = r * math.cos(phi), r * math.sin(phi)
        dirs.append(Vector((x, y, math.sqrt(max(0.0, 1.0 - x * x - y * y)))))
    return dirs


def scene_occluders(context, pool):
    """A BVH of every renderable object in pool (evaluated, world space), or None when there is nothing."""
    dg = context.evaluated_depsgraph_get()
    verts, polys = [], []
    for ob in pool:
        if ob.type not in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}:
            continue
        ob_eval = ob.evaluated_get(dg)
        try:
            m = ob_eval.to_mesh()
        except RuntimeError:
            continue
        if m is None:
            continue
        try:
            base = len(verts)
            mw = ob_eval.matrix_world
            verts.extend(mw @ v.co for v in m.vertices)
            polys.extend([base + i for i in p.vertices] for p in m.polygons)
        finally:
            ob_eval.to_mesh_clear()
    return BVHTree.FromPolygons(verts, polys) if polys else None


# Sun & Shade presets, fitted to the Tint of the source levels (100 welded Near meshes): per corner,
# Tint = shade + sky x (0.5 + 0.5 n.z) + sun x max(0, n.L), searched over sun directions. Only levels the model fits
# well are listed (R^2 0.36-0.57; caves and night levels are hand-painted pools and fit badly). Colours are in light
# units (1.0 = neutral), scaled so open sunlit ground comes out at about 1.25 after the default Exposure, as the
# Ambient model does. shade = the ambient light on an upward face; sky = how much of it a downward face loses.
SPYRO_LIGHT_PRESETS = {
    'STONE_HILL': dict(label="Stone Hill (S1, day)", az=330, el=40, shade=(0.735, 0.605, 0.371),
                       sun=(0.806, 0.615, 0.483), sky=0.29),
    'TOWN_SQUARE': dict(label="Town Square (S1, low warm sun)", az=180, el=25, shade=(0.832, 0.481, 0.462),
                        sun=(1.645, 0.915, 0.451), sky=0.0),
    'LOFTY_CASTLE': dict(label="Lofty Castle (S1, rose shade)", az=60, el=55, shade=(1.120, 0.524, 0.659),
                         sun=(0.546, 0.383, 0.043), sky=0.49),
    'DRAGON_SHORES': dict(label="Dragon Shores (S2, golden)", az=180, el=25, shade=(1.070, 0.606, 0.587),
                          sun=(1.130, 0.546, 0.399), sky=0.44),
    'CLOUD_TEMPLES': dict(label="Cloud Temples (S2, cool shade)", az=195, el=40, shade=(0.600, 0.552, 0.589),
                          sun=(1.169, 0.589, 0.305), sky=0.19),
    'SUNNY_VILLA': dict(label="Sunny Villa (S3, violet shade)", az=300, el=25, shade=(0.739, 0.710, 1.060),
                        sun=(0.942, 0.612, 0.215), sky=0.36),
    'MUSHROOM_SPEEDWAY': dict(label="Mushroom Speedway (S3, purple dusk)", az=0, el=55, shade=(0.668, 0.431, 0.753),
                              sun=(0.866, 0.560, 0.216), sky=0.47),
}


def corner_normals(me, crease):
    """Per-loop normals (object space). Each corner averages, by area, the faces round its vertex that lie within
    `crease` degrees of its own face, so the two sides of a sharper edge light separately (the hard colour step on
    Spyro's creases). crease >= 180 gives the vertex normal on every corner, exactly as a per-vertex bake."""
    if crease >= 180.0:
        return [me.vertices[lp.vertex_index].normal.copy() for lp in me.loops]
    cos_lim = math.cos(math.radians(crease))
    fnorm = [p.normal.copy() for p in me.polygons]
    farea = [p.area for p in me.polygons]
    vfaces = [[] for _ in me.vertices]
    for p in me.polygons:
        for vi in p.vertices:
            vfaces[vi].append(p.index)
    out = [None] * len(me.loops)
    for p in me.polygons:
        n0 = fnorm[p.index]
        for li in p.loop_indices:
            acc = Vector((0.0, 0.0, 0.0))
            for fi in vfaces[me.loops[li].vertex_index]:
                if fnorm[fi].dot(n0) >= cos_lim - 1e-9:
                    acc += fnorm[fi] * farea[fi]
            out[li] = acc.normalized() if acc.length > 1e-12 else n0.copy()
    return out


class _ShadeProps:
    """The Tint shading controls shared by Bake Tint Shading (Object Mode) and Shade Selected Faces (Edit Mode)."""
    light_model: EnumProperty(name="Light", items=[
        ('AMBIENT', "Ambient", "Ambient occlusion and sky light, in grey"),
        ('SPYRO', "Sun & Shade",
         "Ambient occlusion with a coloured shade and a sun, as the Spyro levels are lit: warm on the sunny side, "
         "cool or tinted in shade. Pick a preset fitted to a source level, or Custom"),
    ], default='AMBIENT')
    preset: EnumProperty(name="Preset", items=[('CUSTOM', "Custom", "Use the Sun and Shade settings below")] + [
        (k, v['label'], f"Fitted to {v['label'].split(' (')[0]}'s Tint: sun from {v['az']} degrees, {v['el']} high")
        for k, v in SPYRO_LIGHT_PRESETS.items()], default='STONE_HILL')
    sun_azimuth: FloatProperty(name="Sun Direction", default=330.0, min=0.0, max=360.0,
                               description="Custom: where the sun is, in degrees counter-clockwise from +X")
    sun_elevation: FloatProperty(name="Sun Height", default=40.0, min=0.0, max=90.0,
                                 description="Custom: the sun's angle above the horizon, in degrees")
    sun_colour: FloatVectorProperty(name="Sun", subtype='COLOR', size=3, min=0.0, max=4.0, soft_max=2.0,
                                    default=(0.806, 0.615, 0.483),
                                    description="Custom: light added to faces turned to the sun")
    shade_colour: FloatVectorProperty(name="Shade", subtype='COLOR', size=3, min=0.0, max=4.0, soft_max=2.0,
                                      default=(0.735, 0.605, 0.371),
                                      description="Custom: the light every face gets, sunny side or not; Sky Light "
                                                  "darkens it on faces turned down")
    crease: FloatProperty(name="Crease Angle", default=180.0, min=0.0, max=180.0,
                          description="Corners either side of an edge sharper than this take their own face's light, "
                                      "so the crease shows a hard colour step. The source levels split about a third "
                                      "of their edges over 45 degrees and almost none of the flat ones: try 45. "
                                      "180 = smooth, one colour per vertex")
    pools: BoolProperty(name="Point Lights as Pools", default=False,
                        description="Every visible Point light adds a pool of its colour, strongest at the light and "
                                    "gone at its Custom Distance (2.5 tiles if that is off); 100 W adds about half of "
                                    "neutral at the centre. The source levels' painted light pools are 1.5-3 tiles "
                                    "across")
    samples: IntProperty(name="Rays", default=24, min=4, max=256,
                         description='Rays cast from each corner to find how enclosed it is: more is smoother and '
                                     'slower')
    distance: FloatProperty(name="Distance (tiles)", default=2.0, min=0.01, max=1000.0,
                            description="How far away geometry still darkens a vertex")
    strength: FloatProperty(name="AO Strength", default=0.8, min=0.0, max=1.0,
                            description='How dark enclosed corners get. 0: no darkening, 1: the full occlusion')
    sky: FloatProperty(name="Sky Light", default=0.3, min=0.0, max=1.0,
                       description="Upward-facing surfaces brighter, downward darker")
    exposure: FloatProperty(name="Exposure", default=1.2, min=0.0, max=2.0,
                            description="Overall light. Above 1 brightens open, upward faces past neutral, as the "
                                        "source levels do")
    tint: FloatVectorProperty(name="Tint", subtype='COLOR', size=3, min=0, max=1, default=(1, 1, 1),
                              description='A colour the light is multiplied by')
    multiply: BoolProperty(name="Multiply Existing", default=False,
                           description="Multiply into the existing colours instead of replacing them")

    def draw(self, context):
        """The settings this light uses: Sun & Shade's preset, and the sun's own only for Custom."""
        lay = self.layout
        lay.use_property_split = True
        lay.use_property_decorate = False
        lay.prop(self, 'light_model')
        custom = True
        if self.light_model == 'SPYRO':
            lay.prop(self, 'preset')
            custom = self.preset == 'CUSTOM'
            if custom:
                for name in ('sun_azimuth', 'sun_elevation', 'sun_colour', 'shade_colour'):
                    lay.prop(self, name)
        if custom:                                      # a preset has its own Sky Light
            lay.prop(self, 'sky')
        for name in ('strength', 'distance', 'samples', 'exposure', 'tint', 'crease', 'pools', 'multiply'):
            lay.prop(self, name)
        for name in ('occluders', 'preview_material'):  # Bake Tint Shading's own
            if hasattr(self, name):
                lay.prop(self, name)

    def sun_and_shade(self):
        """(sun direction, sun colour, shade colour, sky) for the Sun & Shade model, from the preset or Custom."""
        p = SPYRO_LIGHT_PRESETS.get(self.preset)
        if p is None:
            az, el, sun, shade, sky = (self.sun_azimuth, self.sun_elevation, tuple(self.sun_colour),
                                       tuple(self.shade_colour), self.sky)
        else:
            az, el, sun, shade, sky = p['az'], p['el'], p['sun'], p['shade'], p['sky']
        a, e = math.radians(az), math.radians(el)
        return Vector((math.cos(a) * math.cos(e), math.sin(a) * math.cos(e), math.sin(e))), sun, shade, sky

    def prepare_light(self, context, tile):
        """Call once per bake, before light_at: caches the sun, the point-light pools and the settings the light
        is made from. Returns light_at as a plain function of (bvh, dirs, p, n, dist, bias): it reads no operator
        setting per vertex (those reads were about half of a bake), and gives the same light to the last bit."""
        self._sun = self.sun_and_shade() if self.light_model == 'SPYRO' else None
        self._pools = []
        if self.pools:
            for ob in context.visible_objects:
                if ob.type == 'LIGHT' and ob.data.type == 'POINT':
                    li = ob.data
                    r = li.cutoff_distance if getattr(li, 'use_custom_distance', False) else 2.5 * tile
                    k = li.energy / 200.0
                    self._pools.append((ob.matrix_world.translation.copy(), max(r, 1e-6),
                                        (li.color[0] * k, li.color[1] * k, li.color[2] * k)))
        self._light = self._light_function()
        return self._light

    def _light_function(self):
        return _light_function(self.strength, self.sky, self.exposure, tuple(self.tint),
                               getattr(self, '_sun', None) if self.light_model == 'SPYRO' else None,
                               tuple(getattr(self, '_pools', ())))

    def light_at(self, bvh, dirs, p, n, dist, bias):
        """(r, g, b) light at world point p with world normal n: 1.0 is PS1 neutral."""
        light = getattr(self, '_light', None) or self._light_function()
        return light(bvh, dirs, p, n, dist, bias)

    def bake_mesh(self, me, mw, bvh, dirs, dist, bias, light_at=None):
        """Light for every vertex (crease 180) or every corner. Returns (light list, per_corner)."""
        light_at = light_at or self.light_at
        nmat = mw.to_3x3().inverted_safe().transposed()
        crease = self.crease
        if crease >= 180.0:
            return [light_at(bvh, dirs, mw @ v.co, (nmat @ v.normal).normalized(), dist, bias)
                    for v in me.vertices], False
        cache, out = {}, []
        verts = me.vertices
        for lp, n in zip(me.loops, corner_normals(me, crease)):
            key = (lp.vertex_index, round(n.x, 4), round(n.y, 4), round(n.z, 4))
            if key not in cache:
                cache[key] = light_at(bvh, dirs, mw @ verts[lp.vertex_index].co, (nmat @ n).normalized(), dist, bias)
            out.append(cache[key])
        return out, True


def _light_function(strength, sky, exposure, tint, sun, pools):
    """light_at(bvh, dirs, p, n, dist, bias) -> (r, g, b) for these settings (sun: Sun & Shade's (direction, sun
    colour, shade colour, sky), or None for Ambient), 1.0 being PS1 neutral."""
    def light_at(bvh, dirs, p, n, dist, bias):
        if n.length < 0.5:
            n = Vector((0.0, 0.0, 1.0))
        s = 1.0
        if strength:
            rot = n.to_track_quat('Z', 'Y').to_matrix()
            o = p + n * bias
            occ = 0.0
            cast = bvh.ray_cast
            for d in dirs:
                hit = cast(o, rot @ d, dist)
                if hit[0] is not None:
                    occ += 1.0 - hit[3] / dist * 0.5
            ao = 1.0 - occ / len(dirs)
            s -= strength * (1.0 - ao)
        if sun is None:
            s *= (1.0 - sky) + sky * (0.5 + 0.5 * n.z)
            s *= exposure
            rgb = [tint[0] * s, tint[1] * s, tint[2] * s]
        else:
            L, sun_c, shade_c, sun_sky = sun
            amb = (1.0 - sun_sky) + sun_sky * (0.5 + 0.5 * n.z)
            lam = max(0.0, n.dot(L))
            rgb = [tint[c] * (shade_c[c] * amb + sun_c[c] * lam) * s * exposure for c in range(3)]
        for centre, radius, colour in pools:
            d = (p - centre).length
            if d < radius:
                w = (1.0 - d / radius) ** 2
                rgb = [rgb[c] + colour[c] * w for c in range(3)]
        return tuple(rgb)
    return light_at


class PS1_OT_vertex_shade(bpy.types.Operator, _ShadeProps):
    """Store light and shade in Tint on the selected meshes: dark corners and bright tops, or a coloured sun and
shade like the Spyro levels. Material Preview shows it"""
    bl_idname = "ps1.vertex_shade"
    bl_label = "Bake Tint Shading"
    bl_options = {'REGISTER', 'UNDO'}

    occluders: EnumProperty(name="Occluders", items=[
        ('VISIBLE', "All Visible", "Every visible object shades the selection"),
        ('SELECTED', "Selected", "Only the selected objects shade each other"),
    ], default='VISIBLE')
    preview_material: BoolProperty(name="Preview Material", default=True,
                                   description='Give a mesh with no material the greybox preview, which shows Tint')

    @classmethod
    def poll(cls, context):
        if any(o.type == 'MESH' for o in context.selected_objects):
            return True
        cls.poll_message_set('Select one or more mesh objects first')
        return False

    def execute(self, context):
        _to_object_mode(context)
        st = settings(context)
        t = tile_size(context)
        targets = []
        for ob in context.selected_objects:
            if ob.type != 'MESH':
                continue
            if linked_from_another_file(ob):
                self.report({'WARNING'}, linked_from_another_file(ob))
                continue
            if any(m.show_viewport for m in ob.modifiers):
                self.report({'WARNING'}, f"{ob.name}: has modifiers - use 'Convert to Mesh Copies' first; skipped")
                continue
            targets.append(ob)
        if not targets:
            return {'CANCELLED'}

        bvh, dirs = None, ()
        if self.strength:
            pool = context.selected_objects if self.occluders == 'SELECTED' else context.visible_objects
            bvh = scene_occluders(context, pool)
            if bvh is None:
                self.report({'WARNING'}, "Nothing shaded: no selected or visible object has faces")
                return {'CANCELLED'}
            dirs = _hemisphere_dirs(self.samples)
        elif not any(ob.data.polygons for ob in targets):
            self.report({'WARNING'}, "Nothing shaded: the selected meshes have no faces")
            return {'CANCELLED'}
        dist = self.distance * t
        light_at = self.prepare_light(context, t)
        point_layers = []
        shaded = 0
        for ob in targets:
            me = ob.data
            if me.users > 1:
                self.report({'WARNING'}, f"{ob.name}: its mesh is shared with other objects, so it was skipped. Make "
                                         "it single-user (Object > Relations > Make Single User) to shade it")
                continue
            mw = ob.matrix_world
            bias = 1e-3 * t
            cols, per_corner = self.bake_mesh(me, mw, bvh, dirs, dist, bias, light_at)
            attr = write_vertex_colours(me, cols, st.colour_attr, self.multiply, st.encoding, per_corner=per_corner)
            if per_corner and attr.domain == 'POINT':
                point_layers.append(ob.name)
            if self.preview_material and not me.materials:          # each target with no material of its own
                me.materials.append(ensure_preview_material(st.colour_attr, st.encoding))
            shaded += 1
        if not shaded:
            return {'CANCELLED'}
        if point_layers:
            self.report({'WARNING'}, f"{', '.join(point_layers)}: '{st.colour_attr}' holds one colour per vertex, "
                                     "so creases cannot split; the corners were averaged")
        self.report({'INFO'}, f"Shaded {shaded} object(s) into '{st.colour_attr}'. "
                              "Material Preview shows the x2 result")
        return {'FINISHED'}


def _recalc_outside(bm, matrix):
    """Blender's Recalculate Outside, made safe for level pieces.

    Closed shells: outside as Blender decides it. Open shells (a bridge deck, a floor, a cliff face) have
    no inside, and Blender's guess can turn them over: an open shell whose near-level faces point down
    on average, as seen in the world, is turned so they point up."""
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    nm = matrix.to_3x3().inverted_safe().transposed()
    seen = set()
    for seed in bm.faces:
        if seed in seen:
            continue
        shell, stack = [], [seed]
        seen.add(seed)
        while stack:
            f = stack.pop()
            shell.append(f)
            for e in f.edges:
                for g in e.link_faces:
                    if g not in seen:
                        seen.add(g)
                        stack.append(g)
        closed = all(len(e.link_faces) == 2 for f in shell for e in f.edges)
        flip = False
        if not closed:
            tilt = 0.0
            for f in shell:
                n = nm @ f.normal
                if n.length > 1e-12 and abs(n.normalized().z) > 0.7:
                    tilt += n.normalized().z * f.calc_area()
            flip = tilt < 0
        if flip:
            bmesh.ops.reverse_faces(bm, faces=shell)


class PS1_OT_cleanup(bpy.types.Operator):
    """Merge coincident or extremely close vertices, remove loose bits and degenerate faces, optionally fix normals"""
    bl_idname = "ps1.cleanup"
    bl_label = "PS1 Cleanup"
    bl_options = {'REGISTER', 'UNDO'}

    merge: BoolProperty(name="Merge Coincident", default=True,
                        description="Merge coincident or extremely close vertices using a tiny, scale-relative threshold "
                                    "(normally 0.001 of the lattice). Check very small intentional gaps afterwards")
    remove_loose: BoolProperty(name="Remove Loose", default=True,
                               description='Delete vertices and edges that belong to no face')
    normals: EnumProperty(name="Normals", items=[
        ('KEEP', "Keep", ""), ('OUTSIDE', "Recalculate Outside", ""), ('INSIDE', "Recalculate Inside", "")],
        default='KEEP',
        description="Keep leaves the faces as they are. Outside turns them all to face out (an open piece, such as a "
                    "floor, faces up); Inside turns them all to face in")
    tris_to_quads: BoolProperty(name="Tris to Quads", default=False,
                                description='Join pairs of triangles into quads where they make a good quad')

    @classmethod
    def poll(cls, context):
        if any(o.type == 'MESH' for o in context.selected_objects):
            return True
        cls.poll_message_set('Select one or more mesh objects first')
        return False

    def execute(self, context):
        _to_object_mode(context)
        dist = max(1e-3 * quantum(context), 1e-7 * tile_size(context)) if quantum(context) > 0 else 1e-6 * tile_size(context)
        report = []
        for ob in context.selected_objects:
            if ob.type != 'MESH':
                continue
            if linked_from_another_file(ob):
                self.report({'WARNING'}, linked_from_another_file(ob))
                continue
            me = ob.data
            if me.users > 1:
                self.report({'WARNING'}, f"{ob.name}: its mesh is shared with other objects, so it was skipped. Make "
                                         "it single-user (Object > Relations > Make Single User) to clean it")
                continue
            if not me.polygons and any(m.type == 'NODES' for m in ob.modifiers):
                self.report({'WARNING'}, f"{ob.name} is a live piece, so it has no mesh of its own to clean; skipped. "
                                         "Use Convert to Mesh Copies first")
                continue
            sc = [abs(c) for c in ob.matrix_world.to_scale() if abs(c) > 1e-9]
            # the LARGEST axis scale: nothing further apart than `dist` in world space is ever merged
            local_dist = dist / (max(sc) if sc else 1.0)
            before = _tri_count(me)
            bm = bmesh.new()
            try:
                bm.from_mesh(me)
                if self.merge:
                    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=local_dist)
                bmesh.ops.dissolve_degenerate(bm, dist=local_dist, edges=bm.edges[:])
                # a cave spine or a Screw profile IS loose edges: never strip those
                keep_edges = not me.polygons or any(m.type in {'SKIN', 'SCREW'} for m in ob.modifiers)
                if self.remove_loose and not keep_edges:
                    bmesh.ops.delete(bm, geom=[e for e in bm.edges if not e.link_faces], context='EDGES')
                    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_edges], context='VERTS')
                if self.normals != 'KEEP':
                    _recalc_outside(bm, ob.matrix_world)
                    if self.normals == 'INSIDE':
                        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
                if self.tris_to_quads:
                    from . import edit_common
                    # the shared join: never across a role, Tint, UV or material boundary (Blender's 40 / 40 limits)
                    edit_common.join_tris(bm, bm.faces[:], **edit_common.JOIN_LIMITS['clean'], matrix=ob.matrix_world)
                nonman = sum(1 for e in bm.edges if len(e.link_faces) > 2)
                bm.to_mesh(me)
            finally:
                bm.free()
            me.update()
            line = f"{ob.name}: {before}->{_tri_count(me)} tris"
            if nonman:
                line += f", {nonman} edges on 3+ faces"
            report.append(line)
        if not report:
            return {'CANCELLED'}
        self.report({'INFO'}, "; ".join(report))
        return {'FINISHED'}
