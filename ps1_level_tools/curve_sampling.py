# SPDX-License-Identifier: GPL-3.0-or-later
"""Curve sampling with frames, shared by the builders that follow a curve, and the generated objects they make."""
import bpy
from mathutils import Vector
from mathutils.geometry import interpolate_bezier
from .core_mesh import (_activate, _copy_placement, _cursor_matrix, _link, _shade_flat, ensure_preview_material,
                        snap_mesh_to_lattice, write_vertex_colours)
from .core_settings import quantum, settings


# ---------------------------------------------------------------------------
# Shared: curve sampling with frames
# ---------------------------------------------------------------------------

def sample_curve_splines(ob, resolution=16):
    """Each spline as a dense polyline: (points, radii, cyclic), object-local space. A NURBS spline is the curve
    Blender draws, not its control points (a NURBS circle's are a square round it); a poly spline is its points."""
    out = []
    for sp in ob.data.splines:
        pts, rad = [], []
        cyc = bool(sp.use_cyclic_u)
        if sp.type == 'BEZIER':
            bp = sp.bezier_points
            n = len(bp)
            if n < 2:
                continue
            for i in range(n if cyc else n - 1):
                a, b = bp[i], bp[(i + 1) % n]
                seg = interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, resolution + 1)
                for k, p in enumerate(seg):
                    if k == 0 and pts:
                        continue
                    pts.append(p.copy())
                    rad.append(a.radius + (b.radius - a.radius) * k / resolution)
            if cyc and len(pts) > 2 and (pts[-1] - pts[0]).length < 1e-9:
                pts.pop()
                rad.pop()
        else:
            drawn = _nurbs_points(sp, resolution) if sp.type == 'NURBS' else None
            if drawn:
                pts, rad = drawn
            else:
                for p in sp.points:
                    pts.append(Vector(p.co[:3]))
                    rad.append(p.radius)
        if len(pts) >= 2:
            out.append((pts, rad, cyc))
    return out


def _nurbs_points(spline, resolution):
    """A NURBS spline as Blender draws it: (points, radii), object-local, `resolution` points a knot span; None where
    Blender draws its control points (too few for its order, or a Bezier knot setting that doesn't fit), as the
    caller does then. Its control points lie off the curve: a NURBS circle's are a square round it. Worked out here,
    not by evaluating a scratch curve, so that it is safe while a panel draws."""
    co = [tuple(p.co) for p in spline.points]
    r = [p.radius for p in spline.points]
    n, order = len(co), max(int(spline.order_u), 2)
    cyclic, endpoint, bezier = bool(spline.use_cyclic_u), bool(spline.use_endpoint_u), bool(spline.use_bezier_u)
    if n < 2 or n < order or (bezier and ((not endpoint and n <= order) or (cyclic and n % (order - 1)))):
        return None
    knots = _nurbs_knots(n, order, cyclic, endpoint, bezier)
    last = n + order - 2 if cyclic else n - 1          # the last knot span drawn
    params = []
    for i in range(order - 1, last + 1):
        a, b = knots[i], knots[i + 1]
        if a != b:
            params.extend(a + (b - a) * s / max(int(resolution), 1) for s in range(max(int(resolution), 1)))
    if not cyclic:
        params.append(knots[last + 1])
    m = n + (order - 1 if cyclic else 0)              # a closed spline's first points come round again
    pts, rad = [], []
    for u in params:
        first, basis = _nurbs_basis(u, order, m, knots)
        idx = [(first + j) % n for j in range(order)]
        w = [b * co[i][3] for b, i in zip(basis, idx)]
        total = sum(w)
        if total <= 0.0:
            return None
        pts.append(Vector([sum(wj * co[i][a] for wj, i in zip(w, idx)) / total for a in range(3)]))
        rad.append(sum(wj * r[i] for wj, i in zip(w, idx)) / total)
    return pts, rad


def _nurbs_knots(n, order, cyclic, endpoint, bezier):
    """Blender's knot vector for a NURBS spline of n points (its curves' calculate_knots)."""
    inner = order - 1 if bezier else 1
    head = (order - (1 if cyclic else 0)) if endpoint else (min(2, inner) if bezier else 1)
    tail = 2 * order - 1 if cyclic else (order if endpoint else 0)
    count = n + order + (order - 1 if cyclic else 0)
    knots = [0.0] * count
    left, at, first = head, 0.0, 0
    if endpoint and cyclic:
        at, first = 1.0, 1
    for i in range(first, count - tail):
        knots[i] = at
        left -= 1
        if left == 0:
            at += 1.0
            left = inner
    for i in range(tail):
        knots[count - tail + i] = at + (knots[i] - knots[0])
    return knots


def _nurbs_basis(u, order, m, knots):
    """(first, weights): the B-spline weights at u of the `order` control points from `first` on, of m in all
    (Cox-de Boor over the span holding u; a knot belongs to the span before it, as in Blender)."""
    size = m + order
    u = min(max(u, knots[0]), knots[size - 1])
    span = next((i for i in range(size - 1) if knots[i] != knots[i + 1] and knots[i] <= u <= knots[i + 1]), 0)
    first = max(span - order + 1, 0)
    end = span
    N = [0.0] * (2 * order)
    N[end - first] = 1.0
    for j in range(2, order + 1):
        if end + j >= size:
            end = size - 1 - j
        for i in range(end - first + 1):
            k = first + i
            d = (u - knots[k]) * N[i] / (knots[k + j - 1] - knots[k]) if N[i] else 0.0
            e = (knots[k + j] - u) * N[i + 1] / (knots[k + j] - knots[k + 1]) if N[i + 1] else 0.0
            N[i] = d + e
    for i in range(end - first + 1, len(N)):
        N[i] = 0.0
    return first, N[:order]


def stations_along(pts, rad, cyclic, spacing=None, at=None):
    """Stations along a polyline: list of (point, horizontal tangent, radius, arc length).
    Either evenly every `spacing`, or at the arc lengths in `at`."""
    P = pts + [pts[0]] if cyclic else list(pts)
    R = rad + [rad[0]] if cyclic else list(rad)
    cum = [0.0]
    for i in range(1, len(P)):
        cum.append(cum[-1] + (P[i] - P[i - 1]).length)
    total = cum[-1]
    if total <= 1e-12:
        return [], 0.0
    if at is None:
        n = max(3 if cyclic else 1, round(total / max(spacing, 1e-9)))
        at = [total * k / n for k in range(n if cyclic else n + 1)]

    def point_at(s):
        s = min(max(s, 0.0), total)
        j = 0
        lo, hi = 0, len(cum) - 2
        while lo <= hi:                       # binary search for the segment
            mid = (lo + hi) // 2
            if cum[mid] <= s:
                j = mid
                lo = mid + 1
            else:
                hi = mid - 1
        seg = cum[j + 1] - cum[j]
        f = 0.0 if seg <= 1e-12 else (s - cum[j]) / seg
        return P[j].lerp(P[j + 1], f), R[j] + (R[j + 1] - R[j]) * f

    out = []
    eps = max(total * 1e-4, 1e-9)
    for s in at:
        p, r = point_at(s)
        if cyclic:
            a, _ = point_at((s - eps) % total)
            b, _ = point_at((s + eps) % total)
        else:
            a, _ = point_at(max(s - eps, 0.0))
            b, _ = point_at(min(s + eps, total))
        t = b - a
        t.z = 0.0
        if t.length < 1e-12:
            t = Vector((1.0, 0.0, 0.0))
        out.append((p, t.normalized(), r, s))
    return out, total


def _new_generated_object(context, source, name, me, hide_source=True):
    ob = bpy.data.objects.new(name, me)
    if source is not None:
        _copy_placement(source, ob)
    else:
        ob.matrix_world = _cursor_matrix(context)
    colls = source.users_collection if source is not None else ()
    if colls:
        for coll in colls:
            coll.objects.link(ob)
    else:
        _link(context, ob)
    if source is not None:
        ob["ps1_source"] = source.name
        if hide_source:
            source.select_set(False)
            source.hide_set(True)
            source.hide_render = True
    _activate(context, ob)
    return ob


def _finish_generated(context, ob, light_rgb=None):
    st = settings(context)
    me = ob.data
    _shade_flat(me)
    if st.snap:
        snap_mesh_to_lattice(me, ob.matrix_world, quantum(context))
    if light_rgb is not None:
        write_vertex_colours(me, [(1.0, 1.0, 1.0)] * len(me.vertices), st.colour_attr, False, st.encoding)
    if not me.materials:
        me.materials.append(st.atlas_material or ensure_preview_material(st.colour_attr, st.encoding))
        from . import spyro_material
        spyro_material.start_on_default_tile(me, context, ob)
