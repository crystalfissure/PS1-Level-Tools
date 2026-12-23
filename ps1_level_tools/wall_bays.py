# SPDX-License-Identifier: GPL-3.0-or-later
"""Repeated architectural bays on a floor border. Work in world space until writing the mesh."""
from bisect import bisect_left, bisect_right
import json
from math import cos, floor, isfinite, pi, sqrt
from random import Random

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from mathutils import Matrix, Vector

from . import contract, edit_common as E
from .package import core

SOURCE = 'ps1_wall_source'
SETTINGS = 'ps1_wall_settings'
START = 'ps1_wall_start'
TILE = 'ps1_wall_tile'

# The public base pattern stays F/R/D/W/B. A single slot can override the
# opening shape without changing other doors or windows in the same run.
FILLS = {
    '.': ('INHERIT', 'Use Layout'), 'F': ('FLAT', 'Flat'), 'R': ('RECESS', 'Recessed'),
    'B': ('BROKEN', 'Broken'), 'd': ('SQUARE_DOOR', 'Square Door'),
    'a': ('ROUND_DOOR', 'Round Door'), 'g': ('POINTED_DOOR', 'Pointed Door'),
    'w': ('SQUARE_WINDOW', 'Square Window'), 'o': ('ROUND_WINDOW', 'Round Window'),
    'v': ('POINTED_WINDOW', 'Pointed Window'),
}
BASE = str.maketrans('dagwov', 'DDDWWW')
SHAPES = {'d': 'SQUARE', 'w': 'SQUARE', 'a': 'ROUND', 'o': 'ROUND', 'g': 'POINTED', 'v': 'POINTED'}
STYLES = {
    'CLOISTER': ('Cloister', 'D D D', 'ROUND', 'STEPPED', 0., .25),
    'GATEHOUSE': ('Gatehouse', 'W D W', 'POINTED', 'BANDED', .5, .5),
    'RUIN': ('Ruined Gate', 'B D B', 'ROUND', 'STEPPED', .7, .25),
    'GARDEN': ('Garden Wall', 'R W R', 'ROUND', 'PLAIN', 0., 0.),
}
UI_FIELDS = {'bay_number', 'bay_fill', 'start_as', 'copy_style', 'preview'}


def _recipe(op):
    return {k: v for k, v in contract.op_recipe(op).items() if k not in UI_FIELDS}


def _style(op, context):
    if op.start_as in STYLES:
        _, pattern, arch, profile, buttress, rise = STYLES[op.start_as]
        op.layout_type, op.pattern, op.arch = 'CUSTOM', pattern, arch
        op.profile, op.buttress, op.rise = profile, buttress, rise
        op.arch_rise, op.sill, op.projection, op.height, op.frame = 1.25, 1.25, .4, 4., .5
        op.reverse, op.overrides, op.copy_style = False, '', ''


def _read_settings(ob):
    try:
        data = json.loads(ob[SETTINGS])
        if not isinstance(data, dict):
            raise ValueError
        props = bpy.ops.ps1.wall_bays.get_rna_type().properties
        for name, value in data.items():
            prop = props.get(name)
            if prop is None:
                continue
            if prop.type == 'ENUM' and (not isinstance(value, str) or value not in prop.enum_items):
                raise ValueError
            if prop.type == 'STRING' and not isinstance(value, str):
                raise ValueError
            if prop.type == 'BOOLEAN' and type(value) is not bool:
                raise ValueError
            if prop.type == 'INT' and type(value) is not int:
                raise ValueError
            if prop.type in {'FLOAT', 'INT'} and (type(value) not in (float, int) or not isfinite(value)
                                                  or not prop.hard_min <= value <= prop.hard_max):
                raise ValueError
        return data
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise E.Refuse('Cannot read this wall recipe. Choose a different wall or rebuild from a border') from exc


def _copy_style(op, context):
    ob = context.scene.objects.get(op.copy_style) if context and op.copy_style else None
    if not has_source(ob):
        return
    before = {}
    try:
        settings = _read_settings(ob)
        props = bpy.ops.ps1.wall_bays.get_rna_type().properties
        for key in PS1_OT_wall_bays.__annotations__:
            if key in UI_FIELDS | {'keep_source', 'count', 'spacing', 'side_counts', 'overrides'}:
                continue
            # A donor saved before a setting existed was built with its default.
            value = settings[key] if key in settings else props[key].default
            before[key] = getattr(op, key)
            setattr(op, key, value)
        op.overrides = settings.get('overrides', '')
        op.start_as = 'CUSTOM'
    except (E.Refuse, ValueError, TypeError, OverflowError):
        for key, value in before.items():
            setattr(op, key, value)
        # Keep the chosen name visible. Execute will explain the refusal.


def _styles_in_scene(op, context, text):
    return [ob.name for ob in context.scene.objects if has_source(ob) and text.casefold() in ob.name.casefold()]


def _fill_get(op):
    index = op.bay_number - 1
    code = op.overrides[index:index + 1]
    return list(FILLS).index(code) if code in FILLS else 0


def _fill_set(op, value):
    index = op.bay_number - 1
    text = op.overrides
    # Direct calls bypass invoke(), where the dialog normally loads every slot.
    if not op.is_property_set('overrides'):
        ob = bpy.context.active_object
        if ob and ((ob.mode == 'OBJECT' and has_source(ob)) or ob.get('ps1_wall_edit_border')):
            try:
                text = _read_settings(ob).get('overrides', '')
            except E.Refuse:
                return  # execute() reports the damaged recipe
    text = text.ljust(index + 1, '.')
    op.overrides = (text[:index] + list(FILLS)[value] + text[index + 1:]).rstrip('.')


def has_source(ob):
    return (ob is not None and ob.type == 'MESH' and isinstance(ob.get(SOURCE), bpy.types.Mesh)
            and isinstance(ob.get(SETTINGS), str))


def _border(bm, matrix, tile):
    # Translation cannot affect the contour. Removing it before subtracting
    # adjacent points keeps the same cuts when a deck is moved in the level.
    matrix = matrix.to_3x3().to_4x4()
    try:
        chains = E.selected_chains(bm, matrix, ignore_region_inside=False)
    except ValueError as exc:
        raise E.Refuse(str(exc)) from exc
    if len(chains) != 1:
        raise E.Refuse('Select one continuous run or loop of floor edges')
    verts, loop, side = chains[0]
    points = [matrix @ v.co for v in verts]
    if max(p.z for p in points) - min(p.z for p in points) > tile * .0001:
        raise E.Refuse('Select a level floor border. The base of every post must be at the same height')
    directions = []
    for i, a in enumerate(verts if loop else verts[:-1]):
        b = verts[(i + 1) % len(verts)]
        edge = E.edge_between(a, b)
        if not side or not edge.is_boundary or E.faces_side([a, b], False, matrix) != -1:
            raise E.Refuse('Use the outside edges of a floor, with one floor face beside each edge')
        d = E.flat(points[(i + 1) % len(verts)] - points[i])
        if d.length < .01 * tile:
            raise E.Refuse('Merge very close vertices along the floor border first')
        directions.append(d.normalized())
    turns = [i for i in range(0 if loop else 1, len(directions))
             if directions[i - 1].dot(directions[i]) < .999999]
    if loop:
        if len(turns) < 3:
            raise E.Refuse('A closed border needs at least three distinct corners')
        start = min(turns, key=lambda i: verts[i].index)
        turns = sorted((i - start) % len(verts) for i in turns)[1:]
        verts = verts[start:] + verts[:start + 1]
    limits = [0, *turns, len(verts) - 1]
    return [verts[a:b + 1] for a, b in zip(limits, limits[1:])], loop


def _measure(op, sides, matrix, tile):
    matrix = matrix.to_3x3()
    distances = [E.cumulative([matrix @ v.co for v in side]) for side in sides]
    op._lengths = [dist[-1] / tile for dist in distances]
    return distances


def _source_border(bm, matrix, tile, source):
    sides, loop = _border(bm, matrix, tile)
    # A reflection reverses the winding used to find the outside. Preserve
    # the saved first edge, including the asymmetric cuts in broken panels.
    if source is not None and START in source:
        try:
            start = tuple(source[START])
            if len(start) != 2 or not all(isinstance(i, int) for i in start):
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise E.Refuse('Invalid saved border direction. Rebuild from the floor edges') from exc
        if start != tuple(v.index for v in sides[0][:2]):
            reflected = Matrix.Diagonal((-1., 1., 1., 1.)) @ matrix
            other, closed = _border(bm, reflected, tile)
            # After editing the border the run may have a new starting
            # point. Only compensate for a genuine reversal.
            if start == tuple(v.index for v in other[0][:2]):
                return other, closed, reflected
    return sides, loop, matrix


def _fit(op):
    # A corner is one continuous post with one leg on each side. Existing subdivision
    # points do not start new bays. Reserve both end posts before spacing the panels.
    plans = []
    op._posts = []
    total = 0
    counts = getattr(op, 'side_counts', '').replace(',', ' ').split()
    if counts and (len(counts) != len(op._lengths) or
                   any(not n.isdecimal() or len(n) > 3 or int(n) > 128 for n in counts)):
        raise E.Refuse(f'Enter {E.plural(len(op._lengths), "count")} from 0 to 128, one per side, or clear Side Counts')
    for i, length in enumerate(op._lengths):
        requested = int(counts[i]) if counts else op.count
        count = requested or max(1, floor((length - op.post) / op.spacing + .5))
        post = op.post
        if not requested:
            # Keep an automatic count within the space available. A short
            # return can narrow its own two post legs without thinning the
            # posts along the rest of the wall.
            count = min(count, max(1, floor((length - post)/(post + .15))))
            if length - 2*post < .15 and length >= 1.-1.e-5 and post <= length:
                post = length * .25
        op._posts.append(post)
        pitch = (length - post) / count
        if pitch - post < .15:
            limit = max(0, floor((length-op.post)/(op.post+.15)))
            hint = (f'Use at most {limit} bays here or reduce Post Width' if limit else
                    f'One bay needs {2*op.post+.15:.3g} tiles. Reduce Post Width or extend this side')
            raise E.Refuse(f'Side {i+1} measures {length:.3g} in tiles. {hint}')
        total += count
        if total > 256:
            raise E.Refuse('Build up to 256 bays at a time. Increase spacing or select a shorter run')
        plans.append((count, pitch))
    if op.layout_type == 'CUSTOM':
        pattern = ''.join(op.pattern.upper().split())
        if not pattern or set(pattern) - set('FRDWB'):
            raise E.Refuse('Use F flat, R recessed, D door, W window or B broken. Try B D W')
        codes = (pattern * (1 + total // len(pattern)))[:total]
        if op.reverse:
            codes = codes[::-1]
    elif op.layout_type == 'DOOR':
        codes = 'R' * (total // 2) + 'D' + 'R' * ((total - 1) // 2)
    else:
        codes = {'FLAT': 'F', 'RECESSED': 'R', 'ARCADE': 'D', 'WINDOWS': 'W', 'RUINS': 'B'}[op.layout_type] * total
    edits = getattr(op, 'overrides', '')
    if set(edits) - FILLS.keys():
        raise E.Refuse('Invalid bay changes. Clear individual bays and try again')
    if edits:
        codes = ''.join(edits[i] if i < len(edits) and edits[i] != '.' else c for i, c in enumerate(codes))
    header = op.height - op.frame
    base = codes.translate(BASE)
    if header < .05 or (set(codes) & set('RFB') and header < op.frame + .05):
        raise E.Refuse('The frame leaves too little room. Increase Wall Height or reduce Frame Height')
    if 'W' in base and header < max(op.frame, op.sill) + .05:
        raise E.Refuse('The sill reaches the header. Lower Window Sill or increase Wall Height')
    if _arched(op, codes):
        arched_window = any(c.translate(BASE) == 'W' and _arched(op, c) for c in codes)
        lower = max(op.frame, op.sill) if arched_window else op.frame if set(codes) & set('RFB') else 0
        if header - op.arch_rise < lower + .05:
            maximum = header - lower - .05
            hint = (f'Use Arch Rise up to {floor(maximum*100)/100:.2f} tiles'
                    if maximum >= .1 else 'Allow more space below the header')
            raise E.Refuse(f'The arch starts too low. {hint} or increase Wall Height')
    return plans, codes


def _arched(op, codes):
    return any(c in 'DWdagwov' and SHAPES.get(c, getattr(op, 'arch', 'SQUARE')) != 'SQUARE' for c in codes)


def _fractions(op, kind):
    """Subdivide plain fields independently of the opening and ruin profiles."""
    if kind in {'F', 'R'} and not getattr(op, 'compact', False):
        columns = getattr(op, 'panel_columns', 1)
        return [i / columns for i in range(1, columns)]
    if kind == 'B':
        return (.14, .26, .36, .55, .69, .82)
    if _arched(op, kind):
        return [(.5 - .5 * cos(pi * i / (2 * op.segments))) for i in range(1, 2 * op.segments)]
    return ()


def _cuts(op, count, pitch, letters, dist, tile, post):
    def snap(cut):
        k = bisect_left(dist, cut)
        near = min(dist[k - 1:k + 1], key=lambda d: abs(d - cut))
        # Check Level Mesh flags unjoined contacts within .02 tiles. Keep
        # new stations outside that distance from an existing deck vertex.
        return near if abs(cut - near) <= .024 * tile else cut

    cuts, spans = [], ['P']
    for i in range(count):
        kind = next(letters)
        left = snap(tile * (i * pitch + post))
        right = snap(tile * (i + 1) * pitch)
        cuts.append(left)
        spans.append(kind)
        for fraction in _fractions(op, kind):
            cut = snap(left + (right - left) * fraction)
            if min(cut - cuts[-1], right - cut) > .024 * tile:
                cuts.append(cut)
                spans.append(kind)
        cuts.append(right)
        spans.append('P')
    return cuts, spans


def _divide(op, sides, distances, plans, codes, tile):
    # Split the actual floor edges. Snap a cut very close to an existing point to
    # that point so a slightly off-grid deck does not pick up slivers.
    stations, kinds, sources = [], [], []
    touched = {}
    letters = iter(codes)
    for side, dist, (count, pitch), post in zip(sides, distances, plans, op._posts, strict=True):
        cuts, spans = _cuts(op, count, pitch, letters, dist, tile, post)
        for i, (a, b) in enumerate(zip(side, side[1:])):
            left, end = dist[i:i + 2]
            source = E.edge_between(a, b).link_faces[0]
            j = bisect_right(cuts, left)
            while True:
                stations.append(a)
                kinds.append(spans[j])
                sources.append(source)
                if j == len(cuts) or cuts[j] >= end:
                    break
                touched[source] = None
                _, a = bmesh.utils.edge_split(E.edge_between(a, b), a, (cuts[j] - left) / (end - left))
                left = cuts[j]
                j += 1
    end = sides[-1][-1]
    if stations[0] is not end:
        stations.append(end)
    return stations, kinds, sources, list(touched)


def _runs(kinds):
    """Consecutive intervals of one kind. Every side begins and ends in a post."""
    first = 0
    for i in range(1, len(kinds) + 1):
        if i == len(kinds) or kinds[i] != kinds[first]:
            yield first, i, kinds[first]
            first = i


def _drops(op, points, kinds, header):
    """Sample a fixed silhouette. Extra deck vertices on a facet must not
    round off one arch more than the next or reroll a panel's damage."""
    drops = [0.0] * len(points)
    for index, (a, b, kind) in enumerate(_runs(kinds)):
        if kind == 'P' or (kind != 'B' and not _arched(op, kind)):
            continue
        distances = E.cumulative(points[a:b + 1])
        knots = (0, *_fractions(op, kind), 1)
        if kind == 'B':
            rng = Random(f'{op.seed}:{index}')
            values = [rng.uniform(.03, .23), rng.uniform(.1, .46), rng.uniform(.48, .86),
                      rng.uniform(.36, .64), 1, rng.uniform(.6, .94), rng.uniform(.14, .58), rng.uniform(.03, .24)]
            if rng.randrange(2):
                values.reverse()
            amplitude = op.damage * (header - op.frame)
        else:
            power = 2 if SHAPES.get(kind, op.arch) == 'ROUND' else 1
            values = [1 - sqrt(max(0, 1 - abs(2 * t - 1) ** power)) for t in knots]
            amplitude = op.arch_rise
        for i, distance in enumerate(distances, a):
            t = distance / distances[-1]
            j = min(bisect_right(knots, t) - 1, len(knots) - 2)
            u = (t - knots[j]) / (knots[j + 1] - knots[j])
            drops[i] = amplitude * (values[j] * (1 - u) + values[j + 1] * u)
    # A subdivided post must carry the courses between its two jambs. Resetting
    # them to full height at each interior vertex leaves a narrow spike.
    loop = len(points) == len(kinds)
    for a, b, kind in _runs(kinds):
        if kind != 'P':
            continue
        if a == 0 and not loop:
            drops[a] = drops[b]
        if b == len(kinds) and not loop:
            drops[b] = drops[a]
        if b - a < 2:
            continue
        first = a
        for end in range(a + 1, b + 1):
            # Keep a genuine turn at full height, including across a closed seam.
            if end < b:
                before = (points[end] - points[end - 1]).normalized()
                after = (points[(end + 1) % len(points)] - points[end]).normalized()
                if before.dot(after) > .999999:
                    continue
            length = (points[end % len(points)] - points[first]).length
            for i in range(first + 1, end):
                t = (points[i] - points[first]).length / length
                drops[i] = (1 - t) * drops[first] + t * drops[end % len(points)]
            first = end
    return drops


def _profile(op):
    """Pairs of height and projection on the exterior. A straight shaft, a
    stepped plinth and capital, or two raised collars. The buttress tapers
    upwards and can be used with any of them."""
    if op.profile == 'PLAIN' and not op.buttress:
        return []
    rows = {
        'PLAIN': [(0, 0), (1, 0)],
        'STEPPED': [(0, 1), (.11, 1), (.17, .5), (.80, .5), (.89, 1), (1, 1)],
        'BANDED': [(0, .52), (.13, .52), (.16, 1), (.24, 1), (.27, .52),
                   (.73, .52), (.76, 1), (.84, 1), (.87, .52), (1, .52)],
    }[op.profile]
    height = op.height + op.rise
    if op.buttress and op.profile == 'PLAIN':
        rows = [(0, 0), (.16, 0), (.76, 0), (1, 0)]
    result = []
    for z, size in rows:
        projection = size * op.projection
        if op.buttress:
            taper = min(1, max(0, (.76 - z) / .6))
            projection += op.buttress * (.12 + .88 * taper)
        result.append((height * z, projection))
    return result


def _supports(op, bm, paint, tile, points, offsets, kinds, sources, loop, heights, rear, tops, profile):
    """Replace each post's rear face with a continuous projecting profile.
    Only the two free sides need triangulation. At a turn the posts share a mitre."""
    matrix = paint.matrix.to_3x3().to_4x4()
    inverse = matrix.inverted()
    up = Vector((0, 0, 1))
    n = len(kinds)
    cache = {}

    def outer(i, r):
        i %= len(points)
        if (i, r) not in cache:
            z, distance = profile[r]
            p = points[i] + tile * (offsets[i] * (op._held_depth + distance) + up * z)
            cache[i, r] = bm.verts.new(inverse @ p)
        return cache[i, r]

    def face(verts, direction, role, light):
        f = paint.face(verts, role, sources[i], light)
        if f is None:
            raise E.Refuse('The support overlaps the wall. Reduce its projection')
        E.orient_world(f, matrix, direction)
        paint.project_uvs(f)
        return f

    for i, kind in enumerate(kinds):
        if kind != 'P':
            continue
        along = E.flat(points[(i + 1) % len(points)] - points[i]).normalized()
        out = Vector((along.y, -along.x, 0))
        for r in range(len(profile) - 1):
            a, b = outer(i, r), outer(i + 1, r)
            if (matrix.to_3x3() @ (b.co - a.co)).dot(along) < .001 * tile:
                raise E.Refuse('A support folds around the corner. Reduce Projection, Buttress or Depth')
            trim = op.profile != 'PLAIN' and profile[r + 1][0] - profile[r][0] < .13 * heights[-1]
            face([a, b, outer(i + 1, r + 1), outer(i, r + 1)], out,
                 'paving' if trim else 'rock', 1 if trim else .9)
        last = len(profile) - 1
        tops.append(face([rear(i, -1), rear(i + 1, -1), outer(i + 1, last), outer(i, last)], up, 'paving', 1))
        for s in (0, 1):
            neighbour = i + 2 * s - 1
            if (loop or 0 <= neighbour < n) and kinds[neighbour % n] == 'P':
                continue
            side = [rear(i + s, k) for k in range(len(heights))]
            side.extend(outer(i + s, r) for r in reversed(range(len(profile))))
            f = face(side, along if s else -along, 'rock', .77)
            tris = bmesh.ops.triangulate(bm, faces=[f], ngon_method='BEAUTY')['faces']
            paint.faces.extend(t for t in tris if t != f)


def _compact(bm, paint, cache, strips, tops):
    """Merge flat portions of a single course before UV tiling. A course stops
    at a post, a turn, a change of material or a change of surface role."""
    cuts = []
    for face, key in strips.items():
        for edge in face.edges:
            if not edge.is_contiguous or edge.link_faces[0] != face:
                continue
            other = edge.link_faces[1]
            if strips.get(other) == key and face.normal.dot(other.normal) > .9999999:
                cuts.append(edge)
    if not cuts:
        return tops
    # The only vertices eligible for removal were made above or behind the
    # deck. Keep every floor corner, including those added for the jambs.
    # Projecting pillars have their own vertex cache. Include them when
    # finding all new faces for atlas mapping, but never include the floor.
    wall = {f for f in paint.faces if f.is_valid}
    made = {v for f in wall for v in f.verts if all(neighbour in wall for neighbour in v.link_faces)}
    cap = {v for f in tops for v in f.verts}
    bmesh.ops.dissolve_edges(bm, edges=cuts, use_verts=False, use_face_split=False)
    redundant = []
    for v in cache.values():
        if v.is_valid and len(v.link_edges) == 2:
            a, b = (edge.other_vert(v).co - v.co for edge in v.link_edges)
            if a.normalized().dot(b.normalized()) < -.9999999:
                redundant.append(v)
    if redundant:
        bmesh.ops.dissolve_verts(bm, verts=redundant, use_face_split=False)
    faces = [f for f in bm.faces if any(v in made for v in f.verts)]
    E.quads_from_ngons(bm, faces)
    E.split_straight_corners(faces)
    paint.faces[:] = [f for f in bm.faces if any(v in made for v in f.verts)]
    for f in paint.faces:
        f.normal_update()
        paint.project_uvs(f)
    return [f for f in paint.faces if all(v in cap for v in f.verts)]


def _panel_depth(points, offsets, loop, tile, depth, fit):
    """Only shorten a wall that would fold. Keep a tenth of a tile at pinched corners."""
    n = len(points)
    runs = range(n if loop else n-1)
    def fits(size, limit):
        back = [p + v * (tile * size) for p, v in zip(points, offsets)]
        return (all((back[(i+1)%n]-back[i]).dot((points[(i+1)%n]-points[i]).normalized())
                    >= limit*tile for i in runs) and
                E.strip_ok(points, [back], [(list(range(n)),back)], loop, .001 * tile))
    if fits(depth,.001):
        return depth
    if not fit:
        raise E.Refuse('The wall folds at this depth. Enable Fit Depth or select a straight side')
    bound = depth
    for i in runs:
        edge = points[(i+1)%n] - points[i]
        loss = (offsets[i]-offsets[(i+1)%n]).dot(edge.normalized())
        if loss > 1.e-5:
            bound = min(bound, (edge.length/tile-.10)/loss)
    for fraction in (1., .75, .5, .25, 0.):
        candidate = max(.08, floor(100*bound*fraction + 1.e-5)/100)
        if candidate < depth and fits(candidate, .05):
            return candidate
    raise E.Refuse('The back of the wall folds at this corner. Select one straight side or widen the inside corner')


def _build(op, bm, paint, tile, verts, kinds, sources, loop):
    matrix = paint.matrix.to_3x3().to_4x4()
    inverse = matrix.inverted()
    points = [matrix @ v.co for v in verts]
    offsets = E.mitre_normals(points, loop)
    op._held_depth = _panel_depth(points, offsets, loop, tile, op.depth, getattr(op, 'fit_depth', True))
    header = op.height - op.frame
    sill = max(op.frame, op.sill)
    # Each column is a stack of solid cells. Emit only the exposed sides. The
    # shared cross-section at each turn closes the corner, including on a loop.
    levels = {0, header, op.height, op.height + op.rise}
    if 'R' in kinds or 'F' in kinds or 'B' in kinds:
        levels.add(op.frame)
    if any(c in 'Wwov' for c in kinds):
        levels.add(sill)
    arch_band = header + op.frame * .64 if _arched(op, kinds) and not op.plain_header else None
    if arch_band is not None:
        levels.add(arch_band)
    heights = sorted(levels)
    drops = _drops(op, points, kinds, header)
    kinds = [c.translate(BASE) for c in kinds]
    profile = _profile(op)
    depths = [0, op._held_depth]
    if 'R' in kinds:
        depths.insert(1, op._held_depth * op.recess)
    up = Vector((0, 0, 1))
    cache = {}

    def vertex(i, j, k):
        i %= len(points)
        if not j and not k:
            return verts[i]
        key = i, j, k
        if key not in cache:
            z = heights[k]
            if z in (header, arch_band):
                z -= drops[i]
            elif op.frame < z < header and z > header - drops[i] - .05:
                # A sill course can also cross a low, broken panel.
                z -= drops[i] * (z - op.frame) / (header - op.frame)
            p = points[i] + tile * (offsets[i] * depths[j] + up * z)
            cache[key] = bm.verts.new(inverse @ p)
        return cache[key]

    def solid(i, j, k):
        if not (0 <= j < len(depths) - 1 and 0 <= k < len(heights) - 1):
            return False
        if not loop and not 0 <= i < len(kinds):
            return False
        kind = kinds[i % len(kinds)]
        z = heights[k]
        if kind == 'P':
            return True
        if kind == 'B':
            return z < header
        if z >= header:
            return z < op.height
        return kind == 'F' or (kind == 'R' and (j > 0 or z < op.frame)) or (kind == 'W' and z < sill)

    tops, strips = [], {}

    def quad(corners, direction, role, light):
        face = paint.face([vertex(*c) for c in corners], role, sources[i], light)
        if face is None:
            raise E.Refuse('A wall face would overlap an existing face. Check the selected border')
        E.orient_world(face, matrix, direction)
        paint.project_uvs(face)
        if op._compact and kind != 'P' and not any(j == 0 and k == 0 for _, j, k in corners):
            strips[face] = (kind, role, light, face.material_index, corners[0][2], direction.z)
        if direction.z > .9 and (heights[corners[0][2]] >= op.height or kind == 'B'):
            tops.append(face)

    for i, kind in enumerate(kinds):
        along = E.flat(points[(i + 1) % len(points)] - points[i]).normalized()
        out = Vector((along.y, -along.x, 0))
        for j in range(len(depths) - 1):
            def horizontal(k, direction, role, light):
                quad([(i, j, k), (i + 1, j, k), (i + 1, j + 1, k), (i, j + 1, k)], direction, role, light)

            # Open underneath, like the deck. Only a doorway carries the walkable
            # floor all the way through, sharing both jambs and the original edge.
            if kind == 'D':
                horizontal(0, up, 'floor', .92)
            for k, z in enumerate(heights[:-1]):
                if not solid(i, j, k):
                    continue
                if k and not solid(i, j, k - 1):
                    horizontal(k, -up, 'mouth', .6)
                if not solid(i, j, k + 1):
                    horizontal(k + 1, up, 'paving', 1.0)
                for s in (0, 1):
                    if not solid(i + 2 * s - 1, j, k):
                        a = i + s
                        quad([(a, j, k), (a, j + 1, k), (a, j + 1, k + 1), (a, j, k + 1)],
                             along if s else -along, 'mouth', .75)
                    if not solid(i, j + 2 * s - 1, k):
                        if profile and kind == 'P' and s:
                            continue
                        b = j + s
                        if kind == 'P':
                            role, light = 'rock', 1.0
                        elif arch_band is not None and kind in 'DW' and z >= header:
                            role, light = ('paving', 1.0) if z == header else ('rock', .86)
                        elif z < header and (kind == 'W' or z >= op.frame):
                            role, light = 'exterior', .72 if kind == 'R' and not s else .9
                        else:
                            role, light = 'paving', .92
                        quad([(i, b, k), (i + 1, b, k), (i + 1, b, k + 1), (i, b, k + 1)],
                             out if s else -out, role, light)
    if profile:
        def rear(i, k):
            return vertex(i, len(depths) - 1, k % len(heights))
        _supports(op, bm, paint, tile, points, offsets, kinds, sources, loop, heights, rear, tops, profile)
    return _compact(bm, paint, cache, strips, tops) if op._compact else tops


class PS1_OT_wall_bays(bpy.types.Operator):
    """Build repeating posts, panels and openings on one level floor border.
    F9 adjusts the result. With Keep Wall Source, use New Wall Variation in Object Mode to revisit the saved deck"""
    bl_idname = 'ps1.wall_bays'
    bl_label = 'Wall Bays from Edges'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True
    geometry_fault_hint = 'Try a shallower wall or leave more room beyond the selected floor edges'

    start_as: EnumProperty(name='Start As', items=[('CUSTOM', 'Custom', 'Use the current dimensions')] +
                           [(key, preset[0], 'Apply the style to the current border') for key, preset in STYLES.items()],
                           options={'SKIP_SAVE'}, update=_style, description='Load a starting style, then fine-tune it')
    copy_style: StringProperty(name='Style From', options={'SKIP_SAVE'}, update=_copy_style, search=_styles_in_scene,
                               description='Copy the look and bay changes from a saved wall in this scene. Keep your spacing')
    side_counts: StringProperty(name='Side Counts', default='', maxlen=1024, options={'SKIP_SAVE'},
                                description='Optional counts in border order, e.g. 3 1 2. Zero fits that side automatically')
    overrides: StringProperty(name='Individual bays', maxlen=256, options={'HIDDEN', 'SKIP_SAVE'},
                              description='Per-bay overrides, indexed from the start of the saved border')
    bay_number: IntProperty(name='Bay', min=1, max=256, default=1, options={'SKIP_SAVE'},
                            description='Bay to edit, counting from one around the selected border')
    bay_fill: EnumProperty(name='Fill', items=[(name, label, 'Override only this bay' if key != '.' else
                           'Return this bay to the layout') for key, (name, label) in FILLS.items()],
                           get=_fill_get, set=_fill_set, options={'SKIP_SAVE'},
                           description='Change this bay independently of the repeating pattern')
    preview: BoolProperty(name='Live Preview', default=True, options={'SKIP_SAVE'},
                          description='Draw the wall and highlight the selected bay in the viewport before committing')
    layout_type: EnumProperty(name='Layout', items=[
        ('RECESSED', 'Recessed Panels', 'Set the panels back between the posts on the deck side'),
        ('FLAT', 'Flat Panels', 'Keep the panels flush with the posts'),
        ('DOOR', 'One Doorway', 'Open one middle bay in the run and recess the others'),
        ('WINDOWS', 'Windows', 'Leave an opening above a solid sill in every bay'),
        ('ARCADE', 'Arcade', 'Open every bay down to floor level'),
        ('CUSTOM', 'Custom', 'Repeat the pattern along the entire border, continuing around corners'),
        ('RUINS', 'Ruined Wall', 'Remove the headers and break the top of each panel. Keep the posts standing')],
        description='Choose what fills the gap between each pair of posts')
    pattern: StringProperty(name='Pattern', default='R D R', maxlen=512,
                            description='Repeat F flat, R recessed, D doorway, W window or B broken. Spaces are optional')
    reverse: BoolProperty(name='Reverse Order', description='Reverse the entire sequence after filling the run')
    count: IntProperty(name='Bays per Side', min=0, max=128, default=0,
                       description='Number of gaps on each straight side. Zero fits the count to the available length and can narrow posts on short sides')
    spacing: FloatProperty(name='Target Spacing (tiles)', default=4.5, min=.25, max=100,
                           description='Approximate distance between post centres. Each side fits a whole number of bays')
    height: FloatProperty(name='Wall Height (tiles)', default=4, min=.25, max=100,
                          description='Height above the selected floor, including the header')
    fit_depth: BoolProperty(name='Fit Depth', default=True,
                            description='On a folding inside corner, try a shallower wall before stopping. Turn off for exact depth')
    depth: FloatProperty(name='Depth (tiles)', default=.5, min=.08, max=20,
                         description='Wall thickness measured outwards from the deck')
    post: FloatProperty(name='Post Width (tiles)', default=.5, min=.08, max=20,
                        description='Width of each upright along the edge. A corner has this width on both sides')
    rise: FloatProperty(name='Post Rise (tiles)', default=.25, min=0, max=10,
                        description='Extra height above the header. Zero gives a level wall top')
    frame: FloatProperty(name='Frame Height (tiles)', default=.5, min=.05, max=20,
                         description='Height of the header over each bay and the base under a solid panel')
    recess: FloatProperty(name='Recess', default=.45, min=.1, max=.9, subtype='FACTOR',
                          description='Fraction of the wall thickness to set a recessed panel back from the deck')
    sill: FloatProperty(name='Window Sill (tiles)', default=1.25, min=.05, max=50,
                        description='Height of the opening above the deck, at least the frame height')
    arch: EnumProperty(name='Opening Shape', items=[
        ('SQUARE', 'Square', 'A level beam across the full width'),
        ('ROUND', 'Round Arch', 'An elliptical arch over each doorway and window'),
        ('POINTED', 'Pointed Arch', 'Two curved halves meet in a peak above the centre')],
        description='Shape of the top of each door and window. The centre height stays fixed')
    arch_rise: FloatProperty(name='Arch Rise (tiles)', default=1.25, min=.1, max=30, soft_max=3,
                             description='How far the arch drops from its centre to each post. Larger values lower the sides')
    plain_header: BoolProperty(name='Plain Header', default=False,
                               description='Omit the extra decorative band above arched openings. Keep the same arch outline and floor cuts')
    segments: IntProperty(name='Segments per Half', default=3, min=1, max=8,
                          description='One makes a simple peak. Higher counts shape each half of the arch. Existing floor corners stay')
    profile: EnumProperty(name='Pillar Profile', items=[
        ('PLAIN', 'Plain', 'Keep the posts flush with the back of the wall'),
        ('STEPPED', 'Plinth and Capital', 'A projecting foot and crown around a slimmer shaft'),
        ('BANDED', 'Double Bands', 'Two raised stone collars around the shaft')],
        description='Decorate the side of the posts facing away from the deck')
    projection: FloatProperty(name='Projection (tiles)', default=.4, min=.08, max=4, soft_max=1,
                              description='Maximum depth added by the pillar profile, beyond the back of the wall')
    buttress: FloatProperty(name='Buttress (tiles)', default=0, min=0, max=10, soft_max=2,
                            description='Extra projection at the foot of each post, tapering towards the crown. Zero turns it off')
    damage: FloatProperty(name='Damage', default=.82, min=.1, max=.95, subtype='FACTOR',
                          description='Depth of the lowest break as a fraction of the panel above its base. Posts stay intact')
    seed: IntProperty(name='Damage Seed', default=0, min=0, max=1000000,
                      description='Change the broken silhouette. The same seed and pattern reproduce the same damage')
    panel_columns: IntProperty(name='Panel Columns', default=1, min=1, max=8,
                              description='Divide each flat or recessed bay evenly across its width. Existing floor '
                                          'corners stay in place. Compact Wall skips these extra cuts')
    compact: BoolProperty(name='Compact Wall', default=False,
                          description='Remove redundant cuts in flat wall courses before tiling. Wider faces can stretch a tile')
    keep_source: BoolProperty(name='Keep Wall Source', default=True,
                              description='Store one copy of the pre-wall deck mesh for later variations. Turn off to save space')

    @classmethod
    def poll(cls, context):
        if context.mode == 'OBJECT' and has_source(context.active_object):
            from . import mesh_workshop
            return mesh_workshop.mesh_poll(context, cls, object_mode=True)
        return E.edit_poll(context, cls)

    def _settings(self, ob, override=False):
        try:
            saved = _read_settings(ob)
            for k in _recipe(self):
                if k in saved and (override or not self.properties.is_property_set(k)):
                    setattr(self, k, saved[k])
                elif override and k not in saved:
                    # A wall saved before this setting existed was built with its default, not the last-used value.
                    setattr(self, k, self.properties.bl_rna.properties[k].default)
        except (ValueError, TypeError, OverflowError, RecursionError) as exc:
            raise E.Refuse('The saved wall settings are unreadable. Build a new run on an open floor border') from exc

    def invoke(self, context, event):
        scratch = None
        try:
            if context.mode == 'OBJECT':
                ob = context.active_object
                self._settings(ob, override=True)
                scratch = bm = bmesh.new()
                bm.from_mesh(ob[SOURCE])
                E.refresh_bmesh(bm)
            else:
                ob, bm = E.begin(context)
            if context.mode == 'EDIT_MESH' and ob.get('ps1_wall_edit_border'):
                self._settings(ob, override=True)
            source = _source(ob)
            tile = _tile(context, ob, source)
            sides, _, _ = _source_border(bm, ob.matrix_world, tile, source)
            _measure(self, sides, ob.matrix_world, tile)
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        finally:
            if scratch is not None:
                scratch.free()
        from . import wall_preview
        wall_preview.begin(self, context)
        try:
            return context.window_manager.invoke_props_dialog(self, width=485)
        except Exception:
            wall_preview.close(self)
            raise

    def check(self, context):
        from . import wall_preview
        wall_preview.refresh(self, context)
        return True

    def cancel(self, context):
        from . import wall_preview
        wall_preview.close(self)

    def draw(self, context):
        ui = self.layout
        if getattr(context, 'mode', '') == 'OBJECT':
            ui.label(text='New copy from the saved deck', icon='DUPLICATE')
            ui.label(text='Later edits stay on the previous version.')
        if hasattr(self, 'start_as'):
            ui.prop(self, 'start_as')
            ui.prop(self, 'copy_style', icon='EYEDROPPER')
            if self.copy_style and not has_source(context.scene.objects.get(self.copy_style)):
                ui.label(text='Choose an object with a saved wall source.', icon='INFO')
        ui.prop(self, 'layout_type')
        if self.layout_type == 'CUSTOM':
            ui.prop(self, 'pattern')
            ui.label(text='F flat, R recess, D door, W window, B broken')
            ui.prop(self, 'reverse')
        ui.prop(self, 'count')
        if len(getattr(self, '_lengths', ())) > 1 or getattr(self, 'side_counts', ''):
            ui.prop(self, 'side_counts')
        if not self.count or getattr(self, 'side_counts', ''):
            ui.prop(self, 'spacing')
        if hasattr(self, 'bay_number'):
            row = ui.row(align=True)
            row.prop(self, 'bay_number')
            row.prop(self, 'bay_fill')
            if getattr(self, '_preview_active', False):
                ui.prop(self, 'preview')
            if getattr(self, '_preview_error', ''):
                ui.label(text=self._preview_error[:63], icon='ERROR')
        sizes = ui.grid_flow(columns=2, align=True) if hasattr(self, 'bay_number') else ui
        for key in ('height', 'depth', 'post', 'rise', 'frame'):
            sizes.prop(self, key)
        ui.prop(self, 'fit_depth')
        pattern = self.pattern.upper() if self.layout_type == 'CUSTOM' else {
            'RECESSED': 'R', 'DOOR': 'RD', 'ARCADE': 'D', 'WINDOWS': 'W', 'RUINS': 'B'}.get(self.layout_type, '')
        changes = getattr(self, 'overrides', '')
        pattern += changes.translate(BASE)
        if 'R' in pattern:
            sizes.prop(self, 'recess')
        if 'W' in pattern:
            sizes.prop(self, 'sill')
        if 'D' in pattern or 'W' in pattern:
            ui.prop(self, 'arch')
            if self.arch != 'SQUARE' or _arched(self, changes):
                arc = ui.row(align=True) if hasattr(self, 'bay_number') else ui
                arc.prop(self, 'arch_rise')
                arc.prop(self, 'segments')
                ui.prop(self, 'plain_header')
        if 'B' in pattern:
            wear = ui.row(align=True) if hasattr(self, 'bay_number') else ui
            wear.prop(self, 'damage')
            wear.prop(self, 'seed')
        ui.prop(self, 'profile')
        profile = ui.row(align=True) if hasattr(self, 'bay_number') else ui
        if self.profile != 'PLAIN':
            profile.prop(self, 'projection')
        profile.prop(self, 'buttress')
        flags = ui.row() if hasattr(self, 'bay_number') else ui
        flags.prop(self, 'compact')
        if not getattr(self, 'compact', False) and (self.layout_type == 'FLAT' or 'F' in pattern or 'R' in pattern):
            ui.prop(self, 'panel_columns')
        if getattr(context, 'mode', '') != 'OBJECT':
            flags.prop(self, 'keep_source')
        if getattr(self, '_lengths', None):
            box = ui.box()
            try:
                plans, codes = _fit(self)
            except E.Refuse as exc:
                for part in str(exc).split('. '):
                    box.label(text=part, icon='ERROR')
                return
            width = min(pitch-post for (_, pitch),post in zip(plans, self._posts))
            if min(self._posts) < self.post:
                box.label(text=f'Short side post width {min(self._posts):.2f} tiles', icon='INFO')
            box.label(text=f"{E.plural(len(codes), 'bay')}   •   Narrowest gap ≈ {width:.2f} tiles")
            current = getattr(self, 'bay_number', 0)
            offset = max(0, min(current - 8, len(codes) - 16))
            box.label(text=('… ' if offset else '') + '   '.join(
                f'[{code.translate(BASE)}]' if i == current else code.translate(BASE)
                for i, code in enumerate(codes[offset:offset + 16], offset + 1))
                + (' …' if len(codes) > offset + 16 else ''))
            if current > len(codes) or len(changes) > len(codes):
                box.label(text='Bays outside the run are inactive until they fit.', icon='INFO')
            if len(plans) > 1:
                box.label(text='Bays by side  ' + ' / '.join(str(n) for n, _ in plans[:12]))
            if _arched(self, codes):
                peak = self.height - self.frame
                box.label(text=f'Arch starts at {peak - self.arch_rise:.2f} and peaks at {peak:.2f} tiles')
            elif 'D' in codes.translate(BASE):
                box.label(text=f'Door height {self.height - self.frame:.2f} tiles')
            depth = self.depth
            if getattr(self, '_preview_active', False) and self.preview and not self._preview_error:
                depth = getattr(self, '_held_depth', self.depth)
                if depth < self.depth:
                    box.label(text=f'Depth held at {depth:.2f} for this corner', icon='INFO')
            if self.profile != 'PLAIN' or self.buttress:
                reach = depth + max(distance for _, distance in _profile(self))
                box.label(text=f'Exterior reach on a straight wall: {reach:.2f} tiles')

    def execute(self, context):
        self.cancel(context)
        if self.copy_style:
            donor = context.scene.objects.get(self.copy_style)
            if not has_source(donor):
                self.report({'WARNING'}, 'Choose a saved wall for Style From, or clear that field')
                return {'CANCELLED'}
            try:
                _read_settings(donor)
            except E.Refuse as exc:
                self.report({'WARNING'}, str(exc))
                return {'CANCELLED'}
        if context.mode == 'OBJECT':
            return self._variation(context)
        if context.edit_object.get('ps1_wall_edit_border'):
            try:
                self._settings(context.edit_object)
            except E.Refuse as exc:
                self.report({'WARNING'}, str(exc))
                return {'CANCELLED'}
        return self._run(context)

    def _variation(self, context):
        from . import identity, mesh_workshop
        ob = context.active_object
        if not has_source(ob):
            self.report({'WARNING'}, 'This mesh has no saved wall source')
            return {'CANCELLED'}
        try:
            self._settings(ob)
            tile = _tile(context, ob, ob[SOURCE])
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if ob.children or contract.shared_placement([ob]) or ob.data.shape_keys:
            self.report({'WARNING'}, 'Use a standalone deck without child objects, shared placements or shape keys')
            return {'CANCELLED'}
        if mesh_workshop.linked_version(ob, True):
            self.report({'WARNING'}, 'Use View Newer to reach the latest version before making another variation')
            return {'CANCELLED'}
        # Build on independent data. Delay the version links and render visibility
        # change until the whole edit, including Check Level Mesh, has succeeded.
        selected = list(context.selected_objects)
        mode = tuple(context.tool_settings.mesh_select_mode)
        identity.fix_copies()
        new = ob.copy()
        data = ob[SOURCE].copy()
        new.data = data
        new['ps1_piece_tile'] = tile
        new.name = ob.name.split(' · wall version')[0] + ' · wall version'
        success = False
        try:
            for collection in ob.users_collection:
                collection.objects.link(new)
            core()._activate(context, new)
            context.tool_settings.mesh_select_mode = (False, True, False)
            bpy.ops.object.mode_set(mode='EDIT')
            if context.edit_object != new:
                raise E.Refuse('The saved deck could not enter Edit Mode')
            result = self._run(context, source=ob[SOURCE])
            bpy.ops.object.mode_set(mode='OBJECT')
            if 'FINISHED' in result:
                mesh_workshop.finish_version(context, ob, new)
                success = True
            return result
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        finally:
            if context.edit_object == new:
                bpy.ops.object.mode_set(mode='OBJECT')
            context.tool_settings.mesh_select_mode = mode
            if not success:
                bpy.data.objects.remove(new, do_unlink=True)
                if not data.users:
                    bpy.data.meshes.remove(data)
                context.view_layer.objects.active = ob
                for previous in selected:
                    previous.select_set(True)

    def _run(self, context, source=None):
        ob = context.edit_object
        self._base = source
        self._variant = source is not None
        tries = [{'_compact': False}] if self.compact else []
        result = E.held_retries(self, context, self._build_wall, tries, _compact=self.compact)
        if 'FINISHED' in result:
            if self._base is not None:
                ob[SOURCE] = self._base
                ob[SETTINGS] = json.dumps(_recipe(self), sort_keys=True)
            else:
                for key in (SOURCE, SETTINGS):
                    if key in ob:
                        del ob[key]
            if 'ps1_wall_edit_border' in ob:
                del ob['ps1_wall_edit_border']
        return result

    @E.guarded
    def _build_wall(self, context):
        deck = context.edit_object
        if self.keep_source and not self._variant and not deck.data.shape_keys and deck.data.users == 1:
            base = E.track_created(deck.data.copy())
            base.use_fake_user = False
            base.name = deck.data.name + ' before wall'
            self._ps1_snap.to_mesh(base)
            self._base = base
        ob, bm, paint, tile = E.start(context)
        if ob.data.users > 1:
            raise E.Refuse('Make the deck mesh single-user before building wall bays')
        source = self._base if self._variant else _source(deck)
        sides, loop, matrix = _source_border(bm, ob.matrix_world, tile, source)
        if self._base is not None and not self._variant:
            self._base[TILE] = tile
            self._base[START] = [v.index for v in sides[0][:2]]
        paint.matrix = matrix
        distances = _measure(self, sides, matrix, tile)
        plans, codes = _fit(self)
        verts, kinds, sources, touched = _divide(self, sides, distances, plans, codes, tile)
        if paint.vert_col is not None:
            paint.original_verts.update(verts)  # Keep interpolated point colours on new deck corners.
        tops = _build(self, bm, paint, tile, verts, kinds, sources, loop)
        E.quads_from_ngons(bm, touched)
        E.split_straight_corners(touched)
        # A narrow post near the origin can look already tiled to the usual
        # UV extent test. These are all fresh projections. Tile them explicitly,
        # leaving every split face on the original deck's painted UVs.
        E.tile_faces_on_atlas(context, ob, bm, paint.faces)
        E.finish(ob, bm, select=tops, preserve_uv=E.new_faces(ob, bm))
        E.record(ob, 'wall_bays', self)
        codes = codes.translate(BASE)
        details = [E.plural(codes.count(code), noun) for code, noun in (
            ('D', 'doorway'), ('W', 'window'), ('B', 'broken panel')) if code in codes]
        summary = ' with ' + ', '.join(details) if details else ''
        added = sum(len(f.verts) - 2 for f in bm.faces) - sum(len(f.verts) - 2 for f in self._ps1_snap.faces)
        fallback = self.compact and not self._compact
        note = ' Kept the original cuts to avoid a mesh fault.' if fallback else ''
        if self._held_depth < self.depth:
            note += f' Depth held at {self._held_depth:.2f} from {self.depth:g} to keep the inside corner clear.'
        if min(self._posts) < self.post:
            note += f' Short sides use narrower posts down to {min(self._posts):.2f} tiles.'
        self._said = ({'WARNING'} if fallback else {'INFO'},
                      f"Built {E.plural(len(codes), 'wall bay')}{summary}. {added} triangles added.{note} F9 adjusts the layout")
        return {'FINISHED'}


def _source(ob):
    if ob.mode == 'OBJECT':
        return ob[SOURCE]
    return ob.data if ob.get('ps1_wall_edit_border') else None


def _tile(context, ob, source):
    if source is None or TILE not in source:
        return E.tile_of(context, ob)
    tile = source[TILE]
    if not isinstance(tile, (int, float)) or not isfinite(tile) or tile <= 0:
        raise E.Refuse('Invalid saved tile size. Rebuild from the deck border')
    return tile


class PS1_OT_edit_wall_border(bpy.types.Operator):
    """Make an editable copy of the original deck. Move a corner, reselect its border and run Wall Bays from Edges"""
    bl_idname = 'ps1.edit_wall_border'
    bl_label = 'Edit Wall Border'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and has_source(context.active_object)

    def execute(self, context):
        from . import mesh_workshop, identity
        ob = context.active_object
        if (ob.children or contract.shared_placement([ob]) or not ob.is_editable or ob.data.shape_keys
                or mesh_workshop.linked_version(ob, True)):
            self.report({'WARNING'}, 'Select the latest standalone wall version without child objects or shape keys')
            return {'CANCELLED'}
        try:
            _read_settings(ob)
            tile = _tile(context, ob, ob[SOURCE])
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        identity.fix_copies()
        new = ob.copy()
        new.data = ob[SOURCE].copy()
        new.name = ob.name + ' · border'
        new['ps1_piece_tile'] = tile
        new['ps1_wall_edit_border'] = True
        del new[SOURCE]
        for collection in ob.users_collection:
            collection.objects.link(new)
        mesh_workshop.finish_version(context, ob, new)
        context.tool_settings.mesh_select_mode = (False, True, False)
        bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'}, 'Edit the deck, then select its border and run Wall Bays from Edges')
        return {'FINISHED'}


register, _unregister = bpy.utils.register_classes_factory((PS1_OT_wall_bays, PS1_OT_edit_wall_border))


def unregister():
    from . import wall_preview
    wall_preview.close()
    _unregister()
