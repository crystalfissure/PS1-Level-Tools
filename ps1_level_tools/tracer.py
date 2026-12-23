# SPDX-License-Identifier: GPL-3.0-or-later
"""Trace Plan from Level: turn a level mesh (a rip's Near region, or your own ground) into a Level Plan.

Every flat walkable patch big enough to be a place becomes a plan area at its height, with its real
outline; a route is threaded through them nearest-first from the area you pick. Then Build Plan
rebuilds it with the Rooms & Walls pieces - a like-for-like way to study a real level, or to start a
new one from a layout you know works.
"""

import bmesh
import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty

from . import ground as G
from . import mesh_audit
from .package import core


# A patch spans at most this many Height Tolerances from its lowest face to its highest: a gentle ramp (12 tiles
# rising 1.5 at the default 0.3) is one area, a long slope is cut into areas near their own heights
SPREAD = 5


def trace_floors(ob, tile, min_area, height_tol, flat):
    """[(z, loop_xy, area_tiles)] for the flat walkable patches of a mesh, largest first (world space)."""
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    mesh_audit.to_world(bm, ob.matrix_world)       # a mirrored level's floors face up as shown
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4 * tile)
    bm.normal_update()
    floors = [f for f in bm.faces if f.normal.z > flat]
    zkey = {f: f.calc_center_median().z for f in floors}
    step, spread = height_tol * tile, SPREAD * height_tol * tile
    seen, out = set(), []
    for f in floors:
        if f in seen:
            continue
        stack, comp = [f], []
        seen.add(f)
        low = high = zkey[f]
        while stack:
            g = stack.pop()
            comp.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    # each face against the neighbour it is reached from (a gentle slope is one patch, a step is
                    # not), and the patch's whole spread capped (SPREAD); measured from the patch's first face, a
                    # 12-tile ramp was cut into four 3-tile bands too small to trace
                    z = zkey.get(h)
                    if z is not None and h not in seen and abs(z - zkey[g]) < step and \
                            max(high, z) - min(low, z) < spread:
                        seen.add(h)
                        stack.append(h)
                        low, high = min(low, z), max(high, z)
        area = sum(x.calc_area() for x in comp) / (tile * tile)
        if area < min_area:
            continue
        verts = {}
        faces = []
        for g in comp:
            ids = []
            for v in g.verts:
                if v.index not in verts:
                    verts[v.index] = len(verts)
                ids.append(verts[v.index])
            faces.append(ids)
        pts = [None] * len(verts)
        bm.verts.ensure_lookup_table()
        for vi, k in verts.items():
            co = bm.verts[vi].co
            pts[k] = (co.x, co.y)
        loops = G.footprint_loops(pts, faces, tile)
        if not loops:
            continue
        loop = max(loops, key=lambda L: abs(G.signed_area(L)))
        if len(loop) < 3 or abs(G.signed_area(loop)) < 1e-6 * tile * tile:
            continue                                # no outline to trace (never an area of no size)
        z = sum(zkey[g] * g.calc_area() for g in comp) / max(sum(g.calc_area() for g in comp), 1e-9)
        out.append((z, loop, area))
    bm.free()
    out.sort(key=lambda r: -r[2])
    return out


KEEP_AREA = 0.8         # a simplified outline keeps at least this share of the traced outline's area


def simplify_outline(loop, tol, tile):
    """(points, tolerance used) for the traced outline `loop` simplified by `tol` (world units): the outline keeps at
    least 3 points and KEEP_AREA of its area, or the tolerance is halved until it does (Simplify 5 on a 5x4-tile
    patch left two points and no area, and Build Plan built from that). The traced outline itself, at tolerance 0,
    when no tolerance down to a thousandth of a tile does."""
    from . import planner as pl
    want = KEEP_AREA * abs(G.signed_area(loop))
    while tol >= 1e-3 * tile:
        simp = pl.dp_simplify(loop, tol)
        if len(simp) >= 3 and abs(G.signed_area(simp)) >= want:
            return simp, tol
        tol /= 2
    return [tuple(p) for p in loop], 0.0


class PS1_OT_plan_trace(bpy.types.Operator):
    """Trace a Level Plan from the active mesh: every flat patch big enough to be a place becomes an area at
    its own height and outline, and a route runs through them nearest-first. Use it on a rip's Near region
    to study a real level, then Build Plan to see it rebuilt"""
    bl_idname = "ps1.plan_trace"
    bl_label = "Trace Plan from Level"
    bl_options = {'REGISTER', 'UNDO'}

    min_area: FloatProperty(name="Smallest Area (sq tiles)", default=20.0, min=1.0, max=5000.0,
                            description="Flat patches smaller than this are left out (steps, ledges, roofs)")
    max_areas: IntProperty(name="Most Areas", default=10, min=1, max=40,
                           description='At most this many flat patches become areas')
    height_tol: FloatProperty(name="Height Tolerance (tiles)", default=0.3, min=0.05, max=2.0,
                              description="Neighbouring floor faces within this height count as one patch. A "
                                          "patch spans at most five times this from its lowest face to its highest, "
                                          "so a long slope becomes several areas at their own heights")
    flat: FloatProperty(name="Flatness", default=0.9, min=0.5, max=0.999,
                        description="How flat a face must be to count as floor (normal Z)")
    simplify: FloatProperty(name="Simplify (tiles)", default=0.5, min=0.0, max=5.0,
                            description="Outline tolerance: bigger = fewer curve points. An area keeps at least 3 "
                                        "points and 80% of its outline's area: where this would cut more, that "
                                        "area uses a smaller tolerance and the report says so")
    start: EnumProperty(name="Route Starts At", items=[
        ('WEST', "West end", ""), ('EAST', "East end", ""), ('SOUTH', "South end", ""), ('NORTH', "North end", ""),
        ('LOWEST', "Lowest area", ""), ('LARGEST', "Largest area", "")], default='WEST',
        description='The area the route begins at; from there it goes to the nearest area each time. West end: the '
                    'area furthest towards -X (East +X, South -Y, North +Y)')
    hide_source: BoolProperty(name="Hide the Mesh", default=False, description='Hide the mesh the plan was traced from')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or ob.type != 'MESH':
            cls.poll_message_set('Select the level mesh to trace a plan from')
            return False
        return True

    def execute(self, context):
        from . import planner as pl
        from . import kits
        api = core()
        api._to_object_mode(context)
        t = api.tile_size(context)
        src = context.active_object
        found = trace_floors(src, t, self.min_area, self.height_tol, self.flat)[:self.max_areas]
        if not found:
            self.report({'ERROR'}, f"No flat floor patches of {self.min_area:g} square tiles or more. Lower Smallest Area, "
                                   f"or raise Height Tolerance for floors that aren't quite level")
            return {'CANCELLED'}
        C = [np.asarray(L).mean(0) for z, L, a in found]
        if self.start == 'LARGEST':
            first = 0
        elif self.start == 'LOWEST':
            first = min(range(len(found)), key=lambda i: found[i][0])
        else:
            axis, sign = {'WEST': (0, 1), 'EAST': (0, -1), 'SOUTH': (1, 1), 'NORTH': (1, -1)}[self.start]
            first = min(range(len(found)), key=lambda i: sign * C[i][axis])
        order = [first]
        left = set(range(len(found))) - {first}
        while left:
            last = C[order[-1]]
            nxt = min(left, key=lambda i: float(np.hypot(*(C[i] - last))))
            order.append(nxt)
            left.remove(nxt)
        made, finer = [], []
        for n, i in enumerate(order):
            z, loop, area = found[i]
            simp, used = loop, 0.0
            if self.simplify > 0:
                simp, used = simplify_outline(loop, self.simplify * t, t)
            simp = G.make_ccw([tuple(p) for p in simp])
            c = np.asarray(simp).mean(0)
            sharp = len(simp) <= 12
            cu = kits.closed_bezier("Area", [(x - c[0], y - c[1]) for x, y in simp], sharp)
            ob = bpy.data.objects.new(f"Area_{n + 1}_Traced", cu)
            ob.location = (c[0], c[1], z)
            pl.plan_collection(context).objects.link(ob)
            ob['ps1_plan_area'] = True
            ob['ps1_traced_from'] = src.name
            a = ob.ps1_area
            a.kind = 'CUSTOM'
            a.style = 'BUILT' if sharp else 'NATURAL'
            hue = (n * 0.61803) % 1.0
            import colorsys
            a.colour = colorsys.hsv_to_rgb(hue, 0.35, 0.85)
            ob.color = (*a.colour, 1.0)
            ob.show_in_front = True
            ob.show_name = True
            made.append(ob)
            if self.simplify > 0 and used < self.simplify * t:
                finer.append((ob.name, used / t))
        cu = bpy.data.curves.new("Plan_Route", 'CURVE')
        cu.dimensions = '3D'
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(len(made) - 1)
        for bp, ob in zip(sp.bezier_points, made):
            bp.co = ob.location
            bp.handle_left_type = bp.handle_right_type = 'AUTO'
        route = bpy.data.objects.new("Plan_Route", cu)
        pl.plan_collection(context).objects.link(route)
        route['ps1_plan_route'] = True
        route.show_in_front = True
        if self.hide_source:
            src.hide_set(True)
        api._activate(context, route)
        hs = sorted(found[i][0] / t for i in order)
        said = (f"Traced {len(made)} areas from '{src.name}', heights {hs[0]:+.2f} to {hs[-1]:+.2f} tiles. Check the "
                "route order, set joins and enclosures, then Build Plan")
        if finer:
            # the tolerance asked for would have flattened these outlines: say what each used instead
            def by(tol):
                return f'{tol:.3g} tile' + ('' if tol == 1 else 's') if tol else 'none (every point kept)'
            if len(finer) == 1:
                said += (f". Simplify {self.simplify:g} tiles would have cut {finer[0][0]} below 3 points or "
                         f"{KEEP_AREA:.0%} of its outline's area, so it is simplified by {by(finer[0][1])} instead")
            else:
                said += (f". Simplify {self.simplify:g} tiles would have cut {len(finer)} outlines below 3 points or "
                         f"{KEEP_AREA:.0%} of their area, so these are simplified less: " +
                         ', '.join(f'{name} by {by(tol)}' for name, tol in finer))
        self.report({'WARNING'} if finer else {'INFO'}, said)
        return {'FINISHED'}


classes = (PS1_OT_plan_trace,)


register, unregister = bpy.utils.register_classes_factory(classes)
