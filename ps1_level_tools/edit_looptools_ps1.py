"""LoopTools-Inspired Low-Poly & Edit Mode Shaping Tools (`ps1_level_tools/edit_looptools_ps1.py`).

Complete Checkpoint 5 + 6 + 7 suite:
1. `space_chain_evenly` (`ps1.edge_space_even`): Evenly spaces vertices along an open or closed mesh
   edge chain, locking endpoints and preserving UVs/Tint.
2. `arc_chain_points` (`ps1.edge_arc_bend`): Bends a selected vertex/edge chain into a clean circular
   or parabolic arc (horizontal curve for ledges/paths or vertical arch for doorways/bridges).
3. `regular_polygon_loop` (`ps1.loop_circle_polygon`): Shapes a selected vertex/edge loop into an
   axis-aligned regular N-gon (hex, octagon, 12-gon) so opposite edges stay parallel to the 2.048m grid.
4. `flatten_points_to_plane` (`ps1.flatten_coplanar`): Flattens selected faces or bent quads onto a best-fit,
   horizontal (walkable Z), or vertical wall plane without shearing atlas UV tiles.
5. `ps1.chamfer_corner`: 1-Click Spyro Low-Poly Corner Chamfer — bevels a sharp vertical wall/cliff corner
   edge chain into a 1-segment (45-degree) or multi-segment quad chamfer, on the mesh in Edit Mode.
6. `bridge_mismatched_chains` & `loft_profiles` (`ps1.loft_loops`): Multi-Ring Loft & Mismatched-Width Bridge —
   lofts across 2, 3, or more edge chains, and cleanly bridges mismatched vertex counts (e.g. 4-vert path to
   6-vert terrace) by keeping the center walk path 100% quad-aligned and placing clean Spyro-style transition
   triangles only at the outer shoulders.

The geometry helpers work in scene units. The Blender operators take every size in tiles
(Level Units, or the mesh's own recorded tile) like the rest of the add-on, and convert.
"""

from typing import Dict, List, Tuple
import math

Vec3 = Tuple[float, float, float]
PS1_TILE_UNIT = 2.048
WALL_HAIR = 0.05      # tiles: the least wall a chamfer leaves beside it (a twentieth, its Width step)


def space_chain_evenly(points: List[Vec3], lock_z: bool = False, cyclic: bool = False) -> List[Vec3]:
    """Redistribute ordered 3D chain points at equal arc-length intervals between locked endpoints."""
    if cyclic and len(points) > 2:
        # Include the closing segment, but do not duplicate the loop's first vertex.
        result = space_chain_evenly(list(points) + [points[0]], lock_z)
        return [(p[0], p[1], points[i][2] if lock_z else p[2])
                for i, p in enumerate(result[:-1])]
    n = len(points)
    if n <= 2:
        return list(points)

    cum = [0.0]
    for i in range(1, n):
        x0, y0, z0 = points[i - 1]
        x1, y1, z1 = points[i]
        dz = 0.0 if lock_z else (z1 - z0)
        cum.append(cum[-1] + math.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2 + dz ** 2))

    total = cum[-1]
    if total < 1e-8:
        return list(points)

    out: List[Vec3] = [points[0]]
    for step in range(1, n - 1):
        target = (step / (n - 1)) * total
        seg = 0
        for j in range(n - 1):
            if cum[j] <= target <= cum[j + 1]:
                seg = j
                break
        d0, d1 = cum[seg], cum[seg + 1]
        t = (target - d0) / (d1 - d0) if (d1 - d0) > 1e-8 else 0.0
        p0, p1 = points[seg], points[seg + 1]
        z_val = points[step][2] if lock_z else (p0[2] + (p1[2] - p0[2]) * t)
        out.append((
            p0[0] + (p1[0] - p0[0]) * t,
            p0[1] + (p1[1] - p0[1]) * t,
            z_val,
        ))
    out.append(points[-1])
    return out


def arc_chain_points(
    points: List[Vec3],
    sagitta: float = PS1_TILE_UNIT,
    plane: str = "XY",
) -> List[Vec3]:
    """Bend an ordered chain into a parabolic arc between its fixed endpoints.

    The arc parameter follows the chain's own plan (XY) length, so existing spacing is kept.
    'XY' bends the chain sideways in plan and keeps every vertex height (a curved ledge that
    still steps or slopes). 'Z' raises the middle and keeps every vertex's plan position
    (an arched deck that still follows a curved route).
    """
    n = len(points)
    if n <= 2 or abs(sagitta) < 1e-8:
        return list(points)

    start, end = points[0], points[-1]
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    dz = end[2] - start[2]
    chord_xy = math.sqrt(dx * dx + dy * dy)
    if chord_xy > 1e-8:
        nx, ny = -dy / chord_xy, dx / chord_xy
    else:
        nx, ny = 1.0, 0.0

    cum = [0.0]
    for a, b in zip(points, points[1:]):
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = cum[-1]
    params = [c / total for c in cum] if total > 1e-8 else [i / (n - 1) for i in range(n)]

    out: List[Vec3] = [tuple(points[0])]
    for i in range(1, n - 1):
        u = params[i]
        arch = 4.0 * u * (1.0 - u)
        x, y, z = points[i]
        if plane == "Z":
            out.append((x, y, start[2] + dz * u + sagitta * arch))
        else:
            out.append((start[0] + dx * u + nx * sagitta * arch,
                        start[1] + dy * u + ny * sagitta * arch, z))
    out.append(tuple(points[-1]))
    return out


def regular_polygon_loop(
    points: List[Vec3],
    radius: float | None = None,
    align_flat_to_axes: bool = True,
    flatten_z: bool = True,
) -> List[Vec3]:
    """Fit a closed loop of 3D points onto a regular N-gon circle in XY with optional axis-aligned flats."""
    n = len(points)
    if n < 3:
        return list(points)

    cx = sum(p[0] for p in points) / n
    cy = sum(p[1] for p in points) / n
    cz = sum(p[2] for p in points) / n

    if radius is None or radius <= 0.0:
        radius = sum(math.sqrt((p[0] - cx) ** 2 + (p[1] - cy) ** 2) for p in points) / n
        if radius < 1e-6:
            radius = PS1_TILE_UNIT

    # Preserve the existing winding and choose the closest docking vertex as the start.
    winding = sum((points[i][0] - cx) * (points[(i + 1) % n][1] - cy)
                  - (points[(i + 1) % n][0] - cx) * (points[i][1] - cy) for i in range(n))
    sign = -1 if winding < 0 else 1
    phase = (math.pi / n) if align_flat_to_axes else math.atan2(points[0][1] - cy, points[0][0] - cx)
    if align_flat_to_axes:
        first = math.atan2(points[0][1] - cy, points[0][0] - cx)
        phase += round((first - phase) / (2 * math.pi / n)) * (2 * math.pi / n)
    out: List[Vec3] = []
    for i, p in enumerate(points):
        angle = sign * (2.0 * math.pi * i / n) + phase
        z_val = cz if flatten_z else p[2]
        out.append((
            cx + radius * math.cos(angle),
            cy + radius * math.sin(angle),
            z_val,
        ))
    return out


def _best_fit_normal(points):
    """Smallest covariance eigenvector, without a NumPy dependency."""
    center = [sum(p[k] for p in points)/len(points) for k in range(3)]
    A = [[sum((p[i]-center[i])*(p[j]-center[j]) for p in points) for j in range(3)] for i in range(3)]
    axes = [[float(i == j) for j in range(3)] for i in range(3)]
    for _ in range(24):
        i, j = max(((0, 1), (0, 2), (1, 2)), key=lambda pair: abs(A[pair[0]][pair[1]]))
        if abs(A[i][j]) < 1e-12:
            break
        theta = .5*math.atan2(2*A[i][j], A[j][j]-A[i][i])
        c, s = math.cos(theta), math.sin(theta)
        ai, aj, cross = A[i][i], A[j][j], A[i][j]
        A[i][i] = c*c*ai - 2*c*s*cross + s*s*aj
        A[j][j] = s*s*ai + 2*c*s*cross + c*c*aj
        A[i][j] = A[j][i] = 0
        for k in range(3):
            if k not in (i, j):
                ki, kj = A[k][i], A[k][j]
                A[k][i] = A[i][k] = c*ki-s*kj
                A[k][j] = A[j][k] = s*ki+c*kj
            vi, vj = axes[k][i], axes[k][j]
            axes[k][i], axes[k][j] = c*vi-s*vj, s*vi+c*vj
    index = min(range(3), key=lambda k: A[k][k])
    return tuple(axes[k][index] for k in range(3))


def flatten_points_to_plane(
    points: List[Vec3],
    mode: str = "Z_LEVEL",
    normal: Vec3 = (0.0, 0.0, 1.0),
) -> List[Vec3]:
    """Project points onto a common plane ('Z_LEVEL' horizontal, 'WALL_XY' vertical, or custom normal)."""
    if not points:
        return []
    n = len(points)
    cx = sum(p[0] for p in points) / n
    cy = sum(p[1] for p in points) / n
    cz = sum(p[2] for p in points) / n

    if mode == "Z_LEVEL":
        return [(p[0], p[1], cz) for p in points]

    nx, ny, nz = _best_fit_normal(points) if mode == 'BEST_FIT' else normal
    if mode == "WALL_XY":
        nz = 0.0
        if math.hypot(nx, ny) < 1e-8:
            xx = sum((p[0]-cx)**2 for p in points)
            yy = sum((p[1]-cy)**2 for p in points)
            xy = sum((p[0]-cx)*(p[1]-cy) for p in points)
            angle = .5*math.atan2(2*xy, xx-yy)
            nx, ny = -math.sin(angle), math.cos(angle)
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-8:
        return list(points)
    nx, ny, nz = nx / length, ny / length, nz / length

    out: List[Vec3] = []
    for x, y, z in points:
        dist = (x - cx) * nx + (y - cy) * ny + (z - cz) * nz
        out.append((x - dist * nx, y - dist * ny, z - dist * nz))
    return out


def bridge_mismatched_chains(
    chain_a_len: int,
    chain_b_len: int,
) -> Dict[str, List[Tuple[Tuple[int, int], ...]]]:
    """Bridge two edge chains of equal or mismatched vertex counts (`chain_a_len` -> `chain_b_len`).

    Strategy for PS1 / Spyro level topology:
    - Keeps the center main path strictly QUAD-based (`quads`) so walkable floor tiles stay aligned.
    - Absorbs any vertex count difference (`|chain_b_len - chain_a_len|`) using clean symmetric shoulder
      triangles (`tris`) on the left and right outer margins.
    - Returns face index tuples where `(0, idx)` refers to `chain_a[idx]` and `(1, idx)` refers to `chain_b[idx]`.
    """
    if chain_a_len < 2 or chain_b_len < 2:
        raise ValueError("Both chains must have at least 2 vertices")

    quads: List[Tuple[Tuple[int, int], Tuple[int, int], Tuple[int, int], Tuple[int, int]]] = []
    tris: List[Tuple[Tuple[int, int], Tuple[int, int], Tuple[int, int]]] = []

    if chain_a_len == chain_b_len:
        for i in range(chain_a_len - 1):
            quads.append(((0, i), (0, i + 1), (1, i + 1), (1, i)))
        return {"quads": quads, "tris": tris}

    # Determine narrower vs wider chain
    swapped = chain_a_len > chain_b_len
    n_small = min(chain_a_len, chain_b_len)
    n_large = max(chain_a_len, chain_b_len)
    diff = n_large - n_small
    left_extra = diff // 2
    right_extra = diff - left_extra

    def ref(row: int, idx: int) -> Tuple[int, int]:
        actual_row = (1 - row) if swapped else row
        return (actual_row, idx)

    # 1. Left shoulder transition triangles
    for k in range(left_extra):
        if not swapped:
            tris.append((ref(0, 0), ref(1, k + 1), ref(1, k)))
        else:
            tris.append((ref(0, 0), ref(1, k), ref(1, k + 1)))

    # 2. Center matched quad corridor (n_small - 1 quads)
    for i in range(n_small - 1):
        j = i + left_extra
        if not swapped:
            quads.append((ref(0, i), ref(0, i + 1), ref(1, j + 1), ref(1, j)))
        else:
            quads.append((ref(1, j), ref(1, j + 1), ref(0, i + 1), ref(0, i)))

    # 3. Right shoulder transition triangles
    base_right = left_extra + (n_small - 1)
    for k in range(right_extra):
        if not swapped:
            tris.append((ref(0, n_small - 1), ref(1, base_right + k + 1), ref(1, base_right + k)))
        else:
            tris.append((ref(0, n_small - 1), ref(1, base_right + k), ref(1, base_right + k + 1)))

    return {"quads": quads, "tris": tris}


def loft_profiles(
    profiles: List[List[Vec3]],
    length_spacing: float = 0.0,
    arch_sagitta: float = 0.0,
) -> Dict[str, List]:
    """Loft across 2, 3, or more ordered 3D vertex chains (`profiles`) with optional span subdivision and arch.

    - If `length_spacing > 0`, subdivides each span between adjacent profiles into equal quad rows
      sized to `length_spacing` (e.g. 2.048m PS1 tiles) while preserving all input profile vertices.
    - Supports both matching vertex counts (pure quad grid) and mismatched profile widths (via
      `bridge_mismatched_chains`: center quad path + symmetric shoulder triangles).
    """
    if len(profiles) < 2:
        raise ValueError("loft_profiles requires at least 2 profile chains")
    if not math.isfinite(length_spacing) or length_spacing < 0 or not math.isfinite(arch_sagitta):
        raise ValueError('Spacing and sagitta must be finite, and spacing must be non-negative')
    if any(len(p) < 2 for p in profiles):
        raise ValueError('Every profile must have at least two vertices')
    expanded_rings: List[List[Vec3]] = [list(profiles[0])]
    source_profiles = [0]
    # Each row carries interpolation references for Blender custom data retention.
    provenance = [(0, 0, 0.0)]

    for p_idx in range(len(profiles) - 1):
        prof_a = profiles[p_idx]
        prof_b = profiles[p_idx + 1]
        if not prof_a or not prof_b:
            raise ValueError("Profile chains cannot be empty")

        # Measure average span distance between prof_a and prof_b centers
        ca = [sum(p[k] for p in prof_a) / len(prof_a) for k in range(3)]
        cb = [sum(p[k] for p in prof_b) / len(prof_b) for k in range(3)]
        span_dist = math.sqrt(sum((cb[k] - ca[k]) ** 2 for k in range(3)))

        sub_steps = 1
        if length_spacing > 0.0 and span_dist > 0.0:
            sub_steps = max(1, int(round(span_dist / length_spacing)))
        if arch_sagitta:
            sub_steps = max(2, sub_steps)
        if sub_steps > 1000 or sum(len(r) for r in expanded_rings) + sub_steps * len(prof_a) > 100000:
            raise ValueError('Loft would create too many vertices; increase Length Spacing')

        def sample(profile, u):
            # Ordered profile interpolation preserves both outer boundaries.
            pos = u * (len(profile) - 1)
            i = min(int(pos), len(profile)-2)
            f = pos-i
            return tuple(profile[i][k]*(1-f) + profile[i+1][k]*f for k in range(3))

        for step in range(1, sub_steps + 1):
            t = step / sub_steps
            arch_z = arch_sagitta * (4.0 * t * (1.0 - t)) if sub_steps > 1 else 0.0
            if step == sub_steps:
                expanded_rings.append(list(prof_b))
                source_profiles.append(len(expanded_rings)-1)
                provenance.append((p_idx+1, p_idx+1, 0.0))
            else:
                ring = [
                    (
                        prof_a[i][0] + (sample(prof_b, i/(len(prof_a)-1))[0] - prof_a[i][0]) * t,
                        prof_a[i][1] + (sample(prof_b, i/(len(prof_a)-1))[1] - prof_a[i][1]) * t,
                        prof_a[i][2] + (sample(prof_b, i/(len(prof_a)-1))[2] - prof_a[i][2]) * t + arch_z,
                    )
                    for i in range(len(prof_a))
                ]
                expanded_rings.append(ring)
                provenance.append((p_idx, p_idx+1, t))

    all_quads = []
    all_tris = []
    for r_idx in range(len(expanded_rings) - 1):
        ring_a = expanded_rings[r_idx]
        ring_b = expanded_rings[r_idx + 1]
        bridged = bridge_mismatched_chains(len(ring_a), len(ring_b))
        for q in bridged["quads"]:
            all_quads.append(tuple((r_idx + rel_r, c_i) for rel_r, c_i in q))
        for tr in bridged["tris"]:
            all_tris.append(tuple((r_idx + rel_r, c_i) for rel_r, c_i in tr))

    return {
        "rings": expanded_rings,
        "quads": all_quads,
        "tris": all_tris,
        "source_profiles": source_profiles,
        "provenance": provenance,
    }


# Blender wiring is optional so the geometry helpers remain usable in generator scripts.
try:
    import bpy
except ImportError:
    bpy = None

if bpy is not None:
    import bmesh
    from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty
    from mathutils import Vector
    from . import edit_common as E

    def _world_points(ob, verts):
        return [tuple(ob.matrix_world @ v.co) for v in verts]

    def _chains(ob, bm):
        try:
            chains = E.selected_chains(bm, ob.matrix_world)
        except ValueError as exc:
            raise E.Refuse(str(exc)) from exc
        return chains

    def _deform_start(context):
        """(object, bmesh, tile) for a shaping tool; sizes in its settings are in tiles."""
        ob, bm = E.begin(context)
        E.require_invertible(ob, 'shaping')
        return ob, bm, E.tile_of(context, ob)

    def _move(ob, verts, points):
        inv = ob.matrix_world.inverted()
        for v, p in zip(verts, points):
            if not all(math.isfinite(c) for c in p):
                raise E.Refuse('These settings would send points off to infinity; use smaller values or a different selection')
            v.co = inv @ Vector(p)

    class _ShapeOperator:
        @classmethod
        def poll(cls, context):
            return E.edit_poll(context, cls)

    class PS1_OT_edge_space_even(_ShapeOperator, bpy.types.Operator):
        """Select branch-free edge chains or loops. Equal arc-length spacing keeps open endpoints and all existing UVs/Tint"""
        bl_idname = 'ps1.edge_space_even'
        check_generated_geometry = True
        bl_label = 'Space Edges Evenly'
        bl_options = {'REGISTER', 'UNDO'}
        lock_z: BoolProperty(name='Keep Vertex Heights', default=False,
                             description='Slide the vertices only across, never up or down')

        @E.guarded
        def execute(self, context):
            ob, bm, _ = _deform_start(context)
            chains = _chains(ob, bm)
            if any(len(vs) < 3 for vs, _, _ in chains):
                raise E.Refuse('Each chain needs at least three vertices to space out (its two ends stay put); select longer '
                               'edge chains or loops (Edge Select, 2)')
            for vs, cyclic, _ in chains:
                points = _world_points(ob, vs)
                _move(ob, vs, space_chain_evenly(points, self.lock_z, cyclic))
            E.finish(ob, bm)
            E.record(ob, 'edge_space_even', self)
            return {'FINISHED'}

    def _arc_contacts(bm, matrix, tile):
        """Visible contacts in world space; never alter the edit mesh or its custom data.

        Use contact identities, not totals: removing one old fault must not hide a new one.
        Keep Check Level Mesh's inset and tile-relative T-junction tolerance so welded
        neighbours remain valid, including walls that turn through a large angle in plan.
        """
        from . import mesh_audit
        probe = bm.copy()
        try:
            probe.transform(matrix)
            for seq in (probe.verts, probe.edges, probe.faces):
                seq.ensure_lookup_table()
                seq.index_update()
            probe.normal_update()
            return (set(mesh_audit.crossing_faces(probe, tile, pairs=True)),
                    set(mesh_audit.t_junctions(probe, tile)))
        finally:
            probe.free()

    class PS1_OT_edge_arc_bend(_ShapeOperator, bpy.types.Operator):
        """Select open edge chains with at least three vertices. Bend a parabolic arc between the fixed endpoints: Horizontal keeps vertex heights, Vertical Arch keeps the route in plan. UVs and Tint stay intact"""
        bl_idname = 'ps1.edge_arc_bend'
        check_generated_geometry = True     # a held arc is checked whole too: near a fold faces lie flat
        bl_label = 'Bend Edge Arc'
        bl_options = {'REGISTER', 'UNDO'}
        sagitta: FloatProperty(name='Sagitta (tiles)', step=25, default=1.0, min=-500, max=500,
                              description='Signed offset at the middle of the arc, in tiles. An arc that would fold '
                                          'the faces attached to the edges is held shallower')
        plane: EnumProperty(name='Plane', items=[('XY', 'Horizontal XY', 'Curve a ledge or path in plan'),
                                                ('Z', 'Vertical Arch', 'Raise or lower the middle in world Z')], default='XY')

        @E.guarded
        def execute(self, context):
            ob, bm, tile = _deform_start(context)
            self._arc_held = None
            chains = _chains(ob, bm)
            if any(cyclic or len(vs) < 3 for vs, cyclic, _ in chains):
                raise E.Refuse('Bend Edge Arc needs open edge chains of at least three vertices (Edge Select, 2); '
                               'for a closed loop use Regular Polygon Loop')
            # A rim chain belongs to existing faces. Replacing a long, cornered floor rim with one
            # arc can turn floor tiles face-down even at the default one-tile Sagitta. Check only
            # faces touching the moved vertices; a loose chain has no surface to fold. A wall may
            # validly turn more than 90 degrees in plan, so compare floor-facing Z, not full normals.
            affected = {f for vs, _, _ in chains for v in vs[1:-1] for f in v.link_faces}
            normal_matrix = E.normal_matrix(ob.matrix_world)
            before = {f: ((normal_matrix @ f.normal).normalized(), f.calc_area()) for f in affected}
            contacts_before = _arc_contacts(bm, ob.matrix_world, tile)
            reference = None
            runs = []
            for vs, _, _ in chains:
                points = _world_points(ob, vs)
                if (Vector(points[-1])-Vector(points[0])).length < 1e-8:
                    raise E.Refuse('The two ends of a chain are in the same place, so there is no line to bend along; '
                                   'select an open chain whose ends are apart')
                # Several chains (both edges of a ledge) bend the same way: run each one in the
                # direction of the first, because the sideways bend follows the chain's direction.
                chord = Vector((points[-1][0]-points[0][0], points[-1][1]-points[0][1]))
                if reference is None:
                    reference = chord
                elif chord.dot(reference) < 0:
                    vs, points = list(reversed(vs)), list(reversed(points))
                if self.plane == 'Z' and math.hypot(points[-1][0]-points[0][0], points[-1][1]-points[0][1]) < 1e-8:
                    raise E.Refuse("A chain's two ends are directly above one another, so Vertical Arch cannot tell which "
                                   'way it runs; select a chain whose ends are apart seen from above')
                runs.append((vs, points))

            def folds(sagitta):
                """Bend every chain by `sagitta` (tiles) from where it was; True when an attached face folds."""
                for vs, points in runs:
                    _move(ob, vs, arc_chain_points(points, sagitta * tile, self.plane))
                for f, (normal, area) in before.items():
                    f.normal_update()
                    world_normal = (normal_matrix @ f.normal).normalized()
                    # a face squashed flat keeps a sliver of area from float noise once the object is moved or
                    # turned (at the origin it came out exactly 0): under a thousandth of its area it is folded, so
                    # the arc is held there too instead of the result check refusing it
                    if (abs(normal.z) > 0.5 and world_normal.z * normal.z < -0.01) or (area > 1e-12 and
                            f.calc_area() < area * 1e-3):
                        return True
                return False
            sagitta = self.sagitta
            if folds(sagitta):
                # hold, don't refuse: an arc the same way that folds nothing, four fifths of the
                # deepest one (just short of a fold the faces lie all but flat on their neighbours), in twentieths of
                # a tile (a fold only grows with the arc's depth)
                good, bad = 0.0, abs(sagitta)
                for _ in range(12):
                    mid = (good + bad) / 2
                    if folds(math.copysign(mid, sagitta)):
                        bad = mid
                    else:
                        good = mid
                held = math.copysign(math.floor(0.8 * good / 0.05 + 1e-9) * 0.05, sagitta)
                if abs(held) < 0.05 - 1e-9 or folds(held):
                    folds(0.0)
                    raise E.Refuse('This arc would fold faces attached to the selected edges. Reverse Sagitta, or '
                                   'bend both sides of a strip together')
                self._arc_held = (f'Sagitta held to {held:g} tiles from {sagitta:g}: a deeper arc would fold faces '
                              f'attached to the selected edges (bend both sides of a strip together for more)')
                sagitta = held
            contacts_after = _arc_contacts(bm, ob.matrix_world, tile)
            if contacts_after[0] - contacts_before[0]:
                raise E.Refuse('This arc would push attached faces through other geometry. Reduce or reverse '
                               'Sagitta, or select a shorter edge run')
            if contacts_after[1] - contacts_before[1]:
                raise E.Refuse('This arc would leave a vertex on an edge it is not joined to (a T-junction). '
                               'Change Sagitta or select a different edge run')
            E.finish(ob, bm)
            E.record(ob, 'edge_arc_bend', self)
            if getattr(self, '_arc_held', None):
                self._said = ({'WARNING'}, self._arc_held)       # said once the result check lets it stand
                self._arc_held = None
            return {'FINISHED'}

    class PS1_OT_loop_circle_polygon(_ShapeOperator, bpy.types.Operator):
        """Select closed edge loops. Fit each to a regular polygon in world XY with grid-facing flats, retaining winding and UVs/Tint"""
        bl_idname = 'ps1.loop_circle_polygon'
        # a Radius that pulls the loop over its neighbours folded faces and left T-junctions without a word
        check_generated_geometry = True
        geometry_fault_hint = 'Give a smaller Radius (0 fits the loop as it is), or select a loop with room round it'
        bl_label = 'Regular Polygon Loop'
        bl_options = {'REGISTER', 'UNDO'}
        radius: FloatProperty(name='Radius (tiles)', step=25, default=0, min=0, max=5000,
                              description='0 fits the average XY radius of each selected loop; otherwise the radius in tiles')
        align_flat_to_axes: BoolProperty(name='Align Flats to Grid', default=True, description="Turn the polygon so a flat side faces along the grid. Off keeps the loop's first vertex where it is")
        flatten_z: BoolProperty(name='Level Height', default=True, description="Put every vertex of the new polygon at the loop's middle height. Off keeps each vertex's own height")

        @E.guarded
        def execute(self, context):
            ob, bm, tile = _deform_start(context)
            chains = _chains(ob, bm)
            if any(not cyclic or len(vs) < 3 for vs, cyclic, _ in chains):
                raise E.Refuse('Regular Polygon Loop needs closed edge loops of at least three vertices (Edge Select, 2; '
                               'Alt+click selects a loop). For an open chain use Bend Edge Arc')
            for vs, _, _ in chains:
                _move(ob, vs, regular_polygon_loop(_world_points(ob, vs), self.radius * tile,
                                                   self.align_flat_to_axes, self.flatten_z))
            E.finish(ob, bm)
            E.record(ob, 'loop_circle_polygon', self)
            return {'FINISHED'}

    class PS1_OT_flatten_coplanar(_ShapeOperator, bpy.types.Operator):
        """Select vertices, edges or faces. Project onto a level floor, vertical wall, or custom plane through their centre; UVs/Tint stay intact"""
        bl_idname = 'ps1.flatten_coplanar'
        # a plane through a wall's lean folded the floor faces joined to its foot over, facing down and lying
        # on others, without a word
        check_generated_geometry = True
        geometry_fault_hint = ('Flattening would fold the faces joined to the selection over: select them too, or '
                               'choose another Plane')
        bl_label = 'Flatten Coplanar'
        bl_options = {'REGISTER', 'UNDO'}
        mode: EnumProperty(name='Plane', items=[('Z_LEVEL', 'Z Level', 'Horizontal plane at the average height'),
            ('BEST_FIT', 'Best Fit', 'Least-squares plane through the selection centre'),
            ('WALL_XY', 'Wall XY', 'Vertical plane; normal from selection when Custom Normal has no XY direction'),
            ('CUSTOM', 'Custom Normal', 'Plane through the selection centre with the given normal')], default='Z_LEVEL')
        normal: FloatVectorProperty(name='Custom Normal', default=(0, 0, 1), size=3,
                                    description='Which way the plane faces, in world space (Custom Normal). Wall XY '
                                                'uses only its X and Y, or the way the selection runs when both are 0')

        @E.guarded
        def execute(self, context):
            ob, bm, _ = _deform_start(context)
            verts = [v for v in bm.verts if v.select and not v.hide]
            if len(verts) < 3:
                raise E.Refuse('Select at least three vertices or a face to flatten')
            if self.mode == 'CUSTOM' and Vector(self.normal).length < 1e-8:
                raise E.Refuse('Custom Normal is zero; give it a direction, such as (0, 0, 1) for a level plane')
            points = _world_points(ob, verts)
            if self.mode == 'WALL_XY' and max(max(p[k] for p in points)-min(p[k] for p in points) for k in (0, 1)) < 1e-8:
                raise E.Refuse('The selection has no width seen from above, so Wall XY cannot tell which way the wall runs; '
                               'select more of the wall, or use the Custom Normal plane')
            _move(ob, verts, flatten_points_to_plane(points, self.mode, tuple(self.normal)))
            E.finish(ob, bm)
            E.record(ob, 'flatten_coplanar', self)
            return {'FINISHED'}

    class PS1_OT_chamfer_corner(_ShapeOperator, bpy.types.Operator):
        """Select a vertical manifold 90-degree wall corner chain. Bevel it into quad rows, clamped to adjacent wall widths; interpolate UVs/Tint"""
        bl_idname = 'ps1.chamfer_corner'
        # the cut corner's cap and the ground it stands in were left five-sided, without a word: they are split
        # into quads and triangles now, and anything else the bevel leaves is checked
        check_generated_geometry = True
        geometry_fault_hint = 'Give a smaller Width, or chamfer the corner before joining it to the faces round it'
        bl_label = 'Chamfer Wall Corner'
        bl_options = {'REGISTER', 'UNDO'}
        width: FloatProperty(name='Width (tiles)', step=25, default=0.5, min=0.01, max=50,
                             description='Diagonal chamfer width in tiles; offsets along the two walls are width / sqrt(2)')
        segments: IntProperty(name='Segments', default=1, min=1, max=16, description="How many segments make the cut: 1 is a straight bevel, more round the corner")

        @E.guarded
        def execute(self, context):
            ob, bm, tile = _deform_start(context)
            if ob.data.shape_keys is not None:
                raise E.Refuse('This mesh has shape keys; apply or remove them (Object Data properties, Shape Keys) '
                               'before chamfering')
            chains = _chains(ob, bm)
            selected = []
            normal_matrix = E.normal_matrix(ob.matrix_world)
            for vs, cyclic, _ in chains:
                if cyclic:
                    raise E.Refuse('That is a closed loop; select only the vertical edges up the wall corner (Edge Select, 2)')
                for a, b in zip(vs, vs[1:]):
                    delta = ob.matrix_world @ b.co - ob.matrix_world @ a.co
                    if delta.length < 1e-8 or math.hypot(delta.x, delta.y) > abs(delta.z) * 0.01:
                        raise E.Refuse('The selection includes edges that are not vertical; select only the vertical edges up '
                                       'the wall corner (Edge Select, 2)')
                    edge = E.edge_between(a, b)
                    if len(edge.link_faces) != 2:
                        raise E.Refuse('A selected edge does not have exactly two faces beside it (it is an open edge, or more '
                                       'than two faces meet there); select the edge where two walls meet')
                    if any(f.hide for f in edge.link_faces):
                        raise E.Refuse('Reveal both wall faces before chamfering their corner')
                    normals = [(normal_matrix @ f.normal).normalized() for f in edge.link_faces]
                    if any(abs(n.z) > 0.05 for n in normals) or abs(normals[0].dot(normals[1])) > 0.17:
                        raise E.Refuse('The faces beside that edge are not two upright walls at a right angle; Chamfer Wall '
                                       'Corner only cuts square corners between walls')
                    if any(len(f.verts) != 4 for f in edge.link_faces):
                        raise E.Refuse('A wall face beside the corner is not four-sided; Chamfer Wall Corner needs quads '
                                       'either side (Face > Tris to Quads can help)')
                    selected.append(edge)
            selected_set = set(selected)
            for vertex in {v for edge in selected for v in edge.verts}:
                for edge in vertex.link_edges:
                    if edge in selected_set or len(edge.link_faces) != 2:
                        continue
                    delta = ob.matrix_world @ edge.other_vert(vertex).co-ob.matrix_world @ vertex.co
                    if abs(delta.z) > 1e-8 and math.hypot(delta.x, delta.y) <= abs(delta.z)*.01:
                        normals = [(normal_matrix @ f.normal).normalized() for f in edge.link_faces]
                        if all(abs(n.z) < .05 for n in normals) and abs(normals[0].dot(normals[1])) < .17:
                            raise E.Refuse('Select the entire vertical corner stack so all wall courses stay joined')
            # a chamfer cuts Width / sqrt(2) back along each wall; reaching the next wall vertex, the bevel's
            # clamp collapsed the wall face beside the corner (Width 1.45 on 1-tile faces: degenerate faces and
            # doubled vertices, and the operator said nothing). Hold Width under the shortest wall edge from the
            # corner, in twentieths of a tile, as Change Chamfer Width's own limit does
            M, inv = ob.matrix_world.copy(), ob.matrix_world.inverted()
            runs = [(M @ e.other_vert(v).co - M @ v.co).length for edge in selected for v in edge.verts
                    for e in v.link_edges if e not in selected_set and
                    abs((M @ e.other_vert(v).co - M @ v.co).z) <= 1e-6 * tile and
                    any(f in e.link_faces for f in edge.link_faces)]
            width, held = self.width, ''
            if runs:
                # and leave at least WALL_HAIR of wall beside it: held to just short of the vertex, a
                # 1.953-tile wall kept 0.009 tile, a sliver the joins read as a T-junction
                most = (min(runs) / tile - WALL_HAIR) * math.sqrt(2)
                if width > most + 1e-9:
                    fit = E.floor_to(most + 1e-9, 0.05)
                    if fit < 0.05 - 1e-9:
                        raise E.Refuse(f'The wall faces beside this corner are {min(runs) / tile:.2g} tiles wide: too '
                                       'narrow to chamfer. Subdivide or merge them wider first')
                    held = (f"; Width held to {E.plural(fit, 'tile')} from {width:g}: wider would collapse the wall faces "
                            f"beside the corner or leave a sliver of them ({E.plural(round(min(runs) / tile, 3), 'tile')} "
                            'wide)')
                    width = fit
            # Bevel in world space so nonuniform object scale cannot alter its width.
            original_coords = {v: v.co.copy() for v in bm.verts}
            affected = {v for edge in selected for face in edge.link_faces for v in face.verts}
            for v in bm.verts:
                v.co = M @ v.co
            bm.normal_update()
            result = bmesh.ops.bevel(bm, geom=selected, offset=width * tile / math.sqrt(2),
                offset_type='OFFSET', segments=self.segments, profile=0.5, affect='EDGES',
                clamp_overlap=True, loop_slide=True, material=-1)
            # the faces across the corner's ends (a cap on top, the ground it stands in) took the bevel's new corners:
            # five-sided or more, split into quads and triangles (world space, as the bevel was cut)
            E.quads_from_ngons(bm, [f for v in result['verts'] for f in v.link_faces
                                    if len(f.verts) > 4 and f not in result['faces']])
            for v in bm.verts:
                # Avoid floating-point round trips on unrelated or hidden geometry.
                v.co = original_coords[v] if v in original_coords and v not in affected else inv @ v.co
            faces = result['faces']
            if not faces or any(f.calc_area() < 1e-10 for f in faces):
                raise E.Refuse('This corner cannot be chamfered without a collapsed face; reduce Width')
            # The result is a face strip, ready for Change Chamfer Width or
            # Unchamfer. Make its selection mode agree with that next action.
            context.tool_settings.mesh_select_mode = (False, False, True)
            bm.select_mode = {'FACE'}
            E.finish(ob, bm, select=faces)
            E.record(ob, 'chamfer_corner', self)
            self.report({'WARNING'} if held else {'INFO'},
                        f"Corner chamfered {E.plural(width, 'tile')} wide up {E.plural(len(selected), 'edge')}" + held)
            return {'FINISHED'}

    def chamfer_rows(bm, faces, M, tile):
        """The rows of a chamfer strip: [(row vertices in order, corner point (world), width (world))].

        The selected faces must be an upright strip between two walls, like the faces Chamfer Wall Corner
        makes: each horizontal row of the strip runs from a vertex on one wall to a vertex on the other, and
        the corner is where the two walls' rows would meet. Raises E.Refuse with the reason otherwise."""
        tol = 1e-4 * tile
        nm = E.normal_matrix(M)
        face_set = set(faces)
        if not faces:
            raise E.Refuse('Select the chamfer faces (Face Select, 3)')
        if any(abs((nm @ f.normal).normalized().z) > 0.35 for f in faces):
            raise E.Refuse('Select only the upright chamfer faces of a wall corner')
        W = {v: M @ v.co for f in faces for v in f.verts}
        strip = {e for f in faces for e in f.edges if abs(W[e.verts[0]].z - W[e.verts[1]].z) <= tol}
        adj = {}
        for e in strip:
            a, b = e.verts
            adj.setdefault(a, []).append(b)
            adj.setdefault(b, []).append(a)
        if set(W) - set(adj):
            raise E.Refuse('Every chamfer face needs a top and bottom edge: select quad rows of an upright strip')
        rows, seen = [], set()
        for start in sorted(adj, key=lambda v: v.index):
            if start in seen:
                continue
            comp, stack = [], [start]
            while stack:
                v = stack.pop()
                if v in seen:
                    continue
                seen.add(v)
                comp.append(v)
                stack.extend(adj[v])
            ends = [v for v in comp if len(adj[v]) == 1]
            if len(ends) != 2 or any(len(adj[v]) > 2 for v in comp):
                raise E.Refuse('Select one strip of chamfer faces, one face wide or one segment set wide, '
                               'with a wall on each side')
            order, prev = [min(ends, key=lambda v: v.index)], None
            while len(order) < len(comp):
                nxt = [o for o in adj[order[-1]] if o is not prev]
                prev = order[-1]
                order.append(nxt[0])
            rows.append(order)
        out = []
        for order in rows:
            sides = []
            for rail, opposite in ((order[0], order[-1]), (order[-1], order[0])):
                along = (W[rail] - W[opposite]).to_2d()
                best = None
                for e in rail.link_edges:
                    if e in strip:
                        continue
                    o = e.other_vert(rail)
                    po = M @ o.co
                    if abs(po.z - W[rail].z) > tol or not any(f not in face_set and abs((nm @ f.normal).normalized().z) < 0.35
                                                             for f in e.link_faces):
                        continue
                    d = (W[rail] - po).to_2d()
                    if d.length < tol:
                        continue
                    score = d.normalized().dot(along.normalized()) if along.length > tol else 0.0
                    if best is None or score > best[0]:
                        best = (score, d.normalized())
                if best is None:
                    raise E.Refuse('The chamfer must sit between two walls: each end of every row needs a wall '
                                   'face beside it. Select only the chamfer faces')
                if along.length > tol and abs(along.normalized().cross(best[1])) < 0.17:
                    raise E.Refuse('These faces run on in line with the wall beside them, so they are part of the '
                                   'wall, not a chamfer. Select only the chamfer faces of a corner')
                sides.append((W[rail].to_2d(), best[1]))
            (p1, d1), (p2, d2) = sides
            cross = d1.x * d2.y - d1.y * d2.x
            if abs(cross) < 0.05:
                raise E.Refuse('The walls on either side are in line, so there is no corner to restore. Select '
                               'the chamfer faces of a corner')
            if abs(d1.dot(d2)) > 0.17:
                # as Chamfer Wall Corner cuts them: two faces of a round tower or a curved wall read as a
                # chamfer, and Change Chamfer Width squeezed them, Unchamfer folded them into a corner
                raise E.Refuse('The walls on either side do not meet at a right angle, so these faces are part of a '
                               'curved or many-sided wall, not a chamfer (Chamfer Wall Corner cuts right-angle '
                               'corners). Select the chamfer faces of a corner')
            r = p2 - p1
            a = (r.x * d2.y - r.y * d2.x) / cross
            b = (r.x * d1.y - r.y * d1.x) / cross
            if a < -tol or b < -tol:
                raise E.Refuse('The walls do not meet beyond the chamfer. Select the chamfer faces of a corner')
            corner = p1 + d1 * a
            if any((W[v].to_2d() - corner).length <= max(tol, 0.05 * min(a, b)) for v in order[1:-1]):
                # a face either side of a sharp corner: Unchamfer deleted them
                raise E.Refuse('These faces meet at a sharp corner already, so there is no chamfer to change. Select '
                               'the chamfer faces of a corner (Chamfer Wall Corner makes one)')
            z = W[order[0]].z
            out.append((order, Vector((corner.x, corner.y, z)), (W[order[0]] - W[order[-1]]).to_2d().length))
        return out

    def _validate_chamfer_positions(bm, proposed, M, tile):
        """Keep every affected face's triangles facing their original direction.

        Checking the chamfer alone misses its adjoining walls collapsing or
        folding when a wider chamfer reaches the next wall column. Validate in
        world space, before applying coordinates, including unselected faces.
        """
        affected = {f for v in proposed for f in v.link_faces}
        world = {v: M @ v.co for f in affected for v in f.verts}
        eps_area = tile * tile * 1e-10
        for tri in bm.calc_loop_triangles():
            if tri[0].face not in affected:
                continue
            verts = [loop.vert for loop in tri]
            a, b, c = (world[v] for v in verts)
            before = (b - a).cross(c - a)
            a, b, c = (proposed.get(v, world[v]) for v in verts)
            after = (b - a).cross(c - a)
            if before.length <= eps_area:
                raise E.Refuse('A face touching the chamfer is already collapsed; repair it before changing Width')
            # Blender's float32 coordinates can leave a microscopic sliver at
            # an exact wall-column limit. Treat that as collapsed as well.
            margin = max(eps_area, before.length * 1e-6)
            if after.length <= margin or before.dot(after) <= margin * before.length:
                raise E.Refuse('That width collapses or turns an adjoining face inside out; choose a smaller width')
        # a wall edge from a moved chamfer vertex to a fixed one that the width shortens under a twentieth
        # of a tile is a sliver of wall (a hair the joins later read as a T-junction): hold short of it as well.
        # Edges within the chamfer move at both ends, so a rounded chamfer's narrow segments are not affected
        hair = WALL_HAIR * tile
        for v in proposed:
            for e in v.link_edges:
                w = e.other_vert(v)
                if w in proposed or not any(f in affected for f in e.link_faces):
                    continue
                before, after = (world[w] - world[v]).length, (world[w] - proposed[v]).length
                if after < hair - 1e-6 * tile and after < before - 1e-6 * tile:
                    raise E.Refuse(f'That width leaves a sliver of wall under {WALL_HAIR:g} tile beside the chamfer; '
                                   'choose a smaller width')

    class PS1_OT_chamfer_width(_ShapeOperator, bpy.types.Operator):
        """Select the faces of a chamfered wall corner (as Chamfer Wall Corner leaves them). Change their width,
or Unchamfer back to a sharp corner. The walls on either side keep their rows, UVs and Tint"""
        bl_idname = 'ps1.chamfer_width'
        bl_label = 'Change Chamfer Width'
        bl_options = {'REGISTER', 'UNDO'}
        mode: EnumProperty(name='Mode', items=[
            ('WIDTH', 'Change Width', 'Make the chamfer this wide, measured straight across'),
            ('SHARP', 'Unchamfer', 'Remove the chamfer faces and meet the walls at a sharp corner again')],
            default='WIDTH')
        width: FloatProperty(name='Width (tiles)', step=25, default=0.5, min=0.01, max=50,
                             description='The new width straight across the chamfer, in tiles')

        def draw(self, context):
            self.layout.prop(self, 'mode', expand=True)
            if self.mode == 'WIDTH':
                self.layout.prop(self, 'width')

        def invoke(self, context, event):
            if self.mode == 'SHARP':
                return self.execute(context)
            try:
                ob, bm, tile = _deform_start(context)
                rows = chamfer_rows(bm, [f for f in bm.faces if f.select and not f.hide], ob.matrix_world, tile)
                self.width = round(sum(w for _o, _c, w in rows) / len(rows) / tile, 2) or self.width
            except E.Refuse:
                pass
            return context.window_manager.invoke_props_dialog(self)

        @E.guarded
        def execute(self, context):
            ob, bm, tile = _deform_start(context)
            if ob.data.shape_keys is not None:
                raise E.Refuse('This mesh has shape keys; apply or remove them (Object Data properties, Shape Keys) '
                               'before changing the chamfer')
            faces = [f for f in bm.faces if f.select and not f.hide]
            rows = chamfer_rows(bm, faces, ob.matrix_world, tile)
            inv = ob.matrix_world.inverted()
            if self.mode == 'SHARP':
                affected = {f for order, _corner, _w in rows for v in order for f in v.link_faces}
                for order, corner, _w in rows:
                    bmesh.ops.pointmerge(bm, verts=order, merge_co=inv @ corner)
                bm.verts.ensure_lookup_table()
                bad = [f for f in affected if f.is_valid and
                       (len(set(f.verts)) < 3 or f.calc_area() < 1e-12)]
                if bad:
                    bmesh.ops.delete(bm, geom=bad, context='FACES_ONLY')
                E.finish(ob, bm)
                E.record(ob, 'chamfer_width', self)
                self.report({'INFO'}, f"Unchamfered {E.plural(len(rows), 'row')}: the walls meet at a sharp corner")
                return {'FINISHED'}
            if any(width < 1e-9 for _order, _corner, width in rows):
                raise E.Refuse('A row of the chamfer has no width, so there is nothing to scale; use Unchamfer instead')

            def positions(new_width):
                proposed = {}
                for order, corner, width in rows:
                    k = new_width * tile / width
                    for v in order:
                        p = ob.matrix_world @ v.co
                        q = corner + (p - corner) * k
                        proposed[v] = Vector((q.x, q.y, p.z))
                return proposed

            # a width that would collapse or turn a wall face beside the chamfer inside out is held to the
            # widest that does not, in twentieths of a tile, as Inset holds its thickness; only a chamfer that
            # cannot grow at all is refused
            use, proposed = self.width, positions(self.width)
            try:
                _validate_chamfer_positions(bm, proposed, ob.matrix_world, tile)
            except E.Refuse as first:
                use = E.floor_to(self.width - 0.05, 0.05)
                while use >= 0.05 - 1e-9:
                    proposed = positions(use)
                    try:
                        _validate_chamfer_positions(bm, proposed, ob.matrix_world, tile)
                        break
                    except E.Refuse:
                        use = round(use - 0.05, 6)
                else:
                    raise first
            for v, p in proposed.items():
                v.co = inv @ p
            E.finish(ob, bm, select=faces)
            E.record(ob, 'chamfer_width', self)
            held = use < self.width - 1e-9
            self.report({'WARNING'} if held else {'INFO'},
                        f"Chamfer {E.plural(use, 'tile')} wide in {E.plural(len(rows), 'row')}"
                        + (f"; Width held to {E.plural(use, 'tile')} from {self.width:g}: wider would collapse a wall face "
                           'beside the corner, leave a sliver of it or turn it inside out' if held else ''))
            return {'FINISHED'}

    def _ordered_profiles(chains, ob, axis):
        rows = [list(vs) for vs, _, _ in chains]
        centers = [sum((ob.matrix_world @ v.co for v in row), Vector()) / len(row) for row in rows]
        if axis == 'AUTO':
            pair = max(((a, b) for a in centers for b in centers), key=lambda p: (p[1]-p[0]).length_squared)
            direction = pair[1]-pair[0]
            if direction.length < 1e-8:
                raise E.Refuse('The profiles all sit in the same place (their centres coincide); move them apart, or set '
                               'Profile Order to an axis')
            primary = max(range(3), key=lambda k: abs(direction[k]))
            if direction[primary] < 0:
                direction.negate()
        else:
            direction = Vector(tuple(float(k == 'XYZ'.index(axis)) for k in range(3)))
        direction.normalize()
        order = sorted(range(len(rows)), key=lambda i: centers[i].dot(direction))
        rows = [rows[i] for i in order]
        cyclic = chains[0][1]
        for i in range(1, len(rows)):
            A, B = rows[i-1], rows[i]
            if cyclic:
                if len(A) != len(B):
                    raise E.Refuse(f'Closed loops need the same number of vertices to loft (these have {len(A)} and {len(B)}); '
                                   'match them, or use open chains for shoulder transitions')
                candidates = []
                for base in (B, list(reversed(B))):
                    for shift in range(len(base)):
                        candidate = base[shift:] + base[:shift]
                        score = sum((ob.matrix_world @ a.co-ob.matrix_world @ b.co).length_squared
                                    for a, b in zip(A, candidate))
                        candidates.append((score, candidate))
                rows[i] = min(candidates, key=lambda item: item[0])[1]
            else:
                direct = (ob.matrix_world @ A[0].co-ob.matrix_world @ B[0].co).length_squared + (ob.matrix_world @ A[-1].co-ob.matrix_world @ B[-1].co).length_squared
                reverse = (ob.matrix_world @ A[0].co-ob.matrix_world @ B[-1].co).length_squared + (ob.matrix_world @ A[-1].co-ob.matrix_world @ B[0].co).length_squared
                if reverse < direct:
                    rows[i].reverse()
        return rows

    def _loop_data(bm, vertex):
        loop = next(iter(vertex.link_loops), None)
        data = {}
        if loop is not None:
            for layer in bm.loops.layers.uv.values():
                data[layer] = tuple(loop[layer].uv)
            for kind in ('color', 'float_color'):
                for layer in getattr(bm.loops.layers, kind).values():
                    data[layer] = tuple(loop[layer])
        return data

    def _mix_data(A, B, t):
        return {layer: tuple(a * (1-t) + b * t for a, b in zip(value, B.get(layer, value)))
                for layer, value in {**B, **A}.items()}

    class PS1_OT_loft_loops(_ShapeOperator, bpy.types.Operator):
        """Select two or more separate boundary/wire profiles. Loft in centroid order, with optional equal rows and arch; mismatch shoulders use triangles"""
        bl_idname = 'ps1.loft_loops'
        bl_label = 'Loft / Bridge Profiles'
        check_generated_geometry = True
        geometry_fault_hint = ('Loft joins profiles that face each other across open space: select runs on the two '
                               'sides of a gap, or use Stitch Edges for runs that share a corner')
        bl_options = {'REGISTER', 'UNDO'}
        length_spacing: FloatProperty(name='Length Spacing (tiles)', step=25, default=0, min=0, max=500,
                                      description='0 bridges profiles directly; positive values target equal rows near this spacing in tiles')
        arch_sagitta: FloatProperty(name='Arch (tiles)', step=25, default=0, min=-500, max=500,
                                    description='World Z rise in the middle of each span between neighbouring profiles, in tiles; a nonzero arch inserts at least a midpoint row')
        order_axis: EnumProperty(name='Profile Order', items=[('AUTO', 'Automatic', 'Order along greatest centre separation'),
            ('X', 'World X', 'Increasing X centre'), ('Y', 'World Y', 'Increasing Y centre'),
            ('Z', 'World Z', 'Increasing Z centre')], default='AUTO')

        @E.guarded
        def execute(self, context):
            ob, bm, paint, tile = E.start(context)
            chains = _chains(ob, bm)
            if len(chains) < 2:
                raise E.Refuse('Select at least two separate profile edge chains or loops')
            if any(c != chains[0][1] for _, c, _ in chains):
                raise E.Refuse('Select either all open profiles or all closed loops')
            if any(len(e.link_faces) > 1 for e in bm.edges if e.select and not e.hide):
                raise E.Refuse('A selected edge already has faces on both sides, so a new surface cannot join it; select '
                               'open edges (on the edge of a surface, or loose) as profiles')
            profiles = _ordered_profiles(chains, ob, self.order_axis)
            points = [_world_points(ob, row) for row in profiles]
            try:
                built = loft_profiles(points, self.length_spacing * tile, self.arch_sagitta * tile)
            except ValueError as exc:
                raise E.Refuse(str(exc)) from exc
            inv = ob.matrix_world.inverted()
            sources = {r: i for i, r in enumerate(built['source_profiles'])}
            original_data = [[_loop_data(bm, v) for v in row] for row in profiles]
            rows, loop_data = [], []
            for r, ring in enumerate(built['rings']):
                if r in sources:
                    rows.append(profiles[sources[r]])
                    loop_data.append(original_data[sources[r]])
                    continue
                ai, bi, t = built['provenance'][r]
                A, B = profiles[ai], profiles[bi]
                new_row, data_row = [], []
                for i, p in enumerate(ring):
                    pos = i/(len(A)-1)*(len(B)-1)
                    j = min(int(pos), len(B)-2)
                    f = pos-j
                    v = bm.verts.new(inv @ Vector(p))
                    # Retain vertex-domain Tint, deform weights and other custom data.
                    v.copy_from_vert_interp((A[i], B[j if f < .5 else j+1]), t)
                    new_row.append(v)
                    target_data = _mix_data(original_data[bi][j], original_data[bi][j+1], f)
                    data_row.append(_mix_data(original_data[ai][i], target_data, t))
                rows.append(new_row)
                loop_data.append(data_row)
            face_refs = built['quads'] + built['tris']
            if chains[0][1]:
                for r in range(len(rows)-1):
                    face_refs.append(((r, len(rows[r])-1), (r, 0), (r+1, 0), (r+1, len(rows[r+1])-1)))
            made = []
            example = next((f for row in profiles for v in row for f in v.link_faces), None)
            role = paint.role_of(example) or 'paving'
            for refs in face_refs:
                verts = [rows[r][i] for r, i in refs]
                # New faces inherit source atlas coordinates and corner colors. A wire
                # profile without loop data uses the add-on's normal tile projection.
                face = paint.face(verts, role, example, light=None)
                if face is None or face.calc_area() < 1e-10:
                    raise E.Refuse('Profiles create an overlapping or collapsed face; reorder or reshape them')
                for loop, (r, i) in zip(face.loops, refs):
                    data = loop_data[r][i]
                    for layer in bm.loops.layers.uv.values():
                        p = ob.matrix_world @ loop.vert.co
                        loop[layer].uv = data.get(layer, (p.x / tile, p.y / tile))
                    for kind in ('color', 'float_color'):
                        for layer in getattr(bm.loops.layers, kind).values():
                            loop[layer] = data.get(layer, (paint.scale, paint.scale, paint.scale, 1))
                made.append(face)
            # One surface facing one way: the way the faces it joins face, and up when it joins none (wire
            # profiles). Turning each face up by itself left neighbours facing opposite ways wherever the surface
            # passed vertical, and against the floor or wall it was lofted from. A tube between closed loops was
            # always turned outward, so one joining two tubes that face inward (a pipe seen from inside) was refused
            # as facing against them: it is turned outward only between wire loops, which have no faces to agree with
            mine = set(made)
            if chains[0][1] and not any(h not in mine for g in made for e in g.edges for h in e.link_faces):
                bmesh.ops.recalc_face_normals(bm, faces=made)
            else:
                from . import edit_fill
                edit_fill._orient(bm, made, ob.matrix_world)
            E.finish(ob, bm, select=made)
            E.record(ob, 'loft_loops', self)
            self._said = ({'INFO'}, f'Lofted {len(profiles)} profiles: {len(made)} faces in {len(rows)-1} spans')
            return {'FINISHED'}

    def _draw_tools(layout):
        for operator in (PS1_OT_edge_space_even, PS1_OT_edge_arc_bend, PS1_OT_loop_circle_polygon,
                         PS1_OT_flatten_coplanar, PS1_OT_chamfer_corner):
            layout.operator(operator.bl_idname, text=operator.bl_label)
        layout.operator(PS1_OT_chamfer_width.bl_idname, text='Change Chamfer Width').mode = 'WIDTH'
        layout.operator(PS1_OT_chamfer_width.bl_idname, text='Unchamfer').mode = 'SHARP'
        layout.operator(PS1_OT_loft_loops.bl_idname, text=PS1_OT_loft_loops.bl_label)
        layout.operator('ps1.stitch_edges', text='Stitch Edges')

    class PS1_MT_looptools(bpy.types.Menu):
        bl_label = 'PS1 LoopTools'
        bl_idname = 'PS1_MT_looptools'

        def draw(self, context):
            _draw_tools(self.layout)

    class PS1_PT_looptools_ps1(bpy.types.Panel):
        bl_label = 'PS1 LoopTools'
        bl_idname = 'PS1_PT_looptools_ps1'
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_category = 'PS1 Tools'
        bl_options = {'DEFAULT_CLOSED'}

        @classmethod
        def poll(cls, context):
            return E.edit_poll(context)       # a panel has no poll message

        def draw(self, context):
            _draw_tools(self.layout.column(align=True))

    def _context_menu(self, context):
        if E.edit_poll(context):
            self.layout.menu(PS1_MT_looptools.bl_idname)

    CLASSES = (PS1_OT_edge_space_even, PS1_OT_edge_arc_bend, PS1_OT_loop_circle_polygon,
               PS1_OT_flatten_coplanar, PS1_OT_chamfer_corner, PS1_OT_chamfer_width, PS1_OT_loft_loops,
               PS1_MT_looptools, PS1_PT_looptools_ps1)

    def register():
        for cls in CLASSES:
            bpy.utils.register_class(cls)
        bpy.types.VIEW3D_MT_edit_mesh_context_menu.append(_context_menu)

    def unregister():
        bpy.types.VIEW3D_MT_edit_mesh_context_menu.remove(_context_menu)
        for cls in reversed(CLASSES):
            bpy.utils.unregister_class(cls)

