# SPDX-License-Identifier: GPL-3.0-or-later
"""Refine existing paths and inspect caves without rebuilding their geometry."""
import math
from itertools import chain
from collections import defaultdict

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import edit_common as E, edit_routes as R

AXES = [('LONG', 'Longer Direction', 'Follow the longer grid direction'),
        ('OTHER', 'Other Direction', 'Use the other direction for a short, wide path')]


def mesh_context(context, deform=False):
    ob, bm = E.begin(context)
    E.require_invertible(ob, 'changing it')
    if deform and ob.data.shape_keys:
        raise E.Refuse('Apply or remove shape keys before changing the path width')
    return ob, bm, ob.matrix_world, E.tile_of(context, ob)


def validate_strip(faces, coords, tile):
    polygons = [[coords[v] for v in f.verts] for f in faces]
    eps = tile * 1e-6
    for pp in polygons:
        turns = [R.cross(pp[k], pp[(k+1) % 4], pp[(k+2) % 4]) for k in range(4)]
        if not (all(x > eps*eps for x in turns) or all(x < -eps*eps for x in turns)):
            raise E.Refuse('The path folds or collapses at a corner. Reduce the width change or open out the bend')
    R.no_overlaps(polygons, eps, 'The path overlaps itself. Reduce the width change or open out the bends')


def smoothstep(x):
    x = max(0.0, min(1.0, x))
    return x*x*(3.0-2.0*x)


def bank_uvs(pts, rail_a, rail_b, up, tile):
    """Tile UVs for a steep bank's face [a, a', b', b] (a and a' out from rail point A, b and b' out from the next one,
    B), as Paint.wall_uvs gives a wall: u along the rail from A's side, v up the slope from the rail's height, a tile a
    tile. up: 1 where the bank climbs away from the path, -1 where it falls."""
    rails = (rail_a, rail_a, rail_b, rail_b)
    along = (0.0, 0.0, (pts[2] - pts[1]).length, (pts[3] - pts[0]).length)
    return [(s / tile, (r.z + up * (p - r).length) / tile) for p, r, s in zip(pts, rails, along)]


class PS1_OT_path_shoulders(bpy.types.Operator):
    """Add flat verges or sloping banks to the free sides of a selected quad path.
Grade and widen the path first. Original vertices, faces, UVs and Tint stay fixed.
The bands share the path edges. Width is held if the new faces would run into the mesh"""
    bl_idname = 'ps1.path_shoulders'
    bl_label = 'Path Shoulders / Banks'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True
    geometry_fault_hint = 'Choose the free side or move the obstruction away from the path'
    width: FloatProperty(name='Width per Side (tiles)', step=25, default=1, min=.1, max=100,
                         description='How far each verge or bank reaches out from the side of the path')
    rise: FloatProperty(name='Outer Rise (tiles)', step=25, default=0, min=-100, max=100,
                        description='World-height offset from each path edge: zero makes a flat verge, negative slopes down')
    sides: EnumProperty(name='Sides', items=[('BOTH', 'Both Sides', 'Build on both free side rails'),
                        ('FIRST', 'First Side', 'Build on the first grid rail; use Other Side to switch'),
                        ('OTHER', 'Other Side', 'Build on the opposite grid rail')], default='BOTH')
    divisions: IntProperty(name='Width Divisions', default=1, min=1, max=16,
                           description='Number of quad bands across each shoulder')
    surface: EnumProperty(name='Surface', items=[('grass', 'Grass', 'A grassy verge or bank'),
                          ('rock', 'Rock', 'An exposed rock bank'), ('paving', 'Paving', 'A paved verge')], default='grass')
    axis: EnumProperty(name='Route Axis', items=AXES, default='LONG')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        for name in ('sides', 'width', 'rise', 'divisions', 'surface', 'axis'):
            self.layout.prop(self, name)
        self.layout.label(text='Grade and widen first. Path stays fixed.', icon='LOCKED')

    def execute(self, context):
        def narrower():
            width = self.width
            while width > 0.100001 and (self._bank_fold or self._guard_faults):
                width = max(0.1, width / 2)
                yield {'_bank_width': width}
        return E.held_retries(self, context, self._build, narrower(), retry_refusals=True, _bank_width=self.width)

    @R.guarded
    def _build(self, context):
        self._bank_fold = False
        ob, bm, paint, tile = R.paint_start(context)
        M, inv = ob.matrix_world, ob.matrix_world.inverted()
        faces = E.selected_faces(bm)
        rows = R.strip_axes(faces, M)[self.axis == 'OTHER'][1]
        sides = (0, -1) if self.sides == 'BOTH' else ((0,) if self.sides == 'FIRST' else (-1,))
        if (len(rows)-1)*len(sides)*self.divisions > 10000:
            raise E.Refuse('More than 10,000 shoulder faces: reduce Width Divisions or select a shorter strip')
        world = {v: M @ v.co for row in rows for v in row}
        validate_strip(faces, world, tile)
        eps = tile*1e-6
        polygons = [[world[v] for v in f.verts] for f in faces]
        plans = []
        for side in sides:
            rail = [row[side] for row in rows]
            edges = [E.edge_between(a, b) for a, b in zip(rail, rail[1:])]
            if any(e is None or len(e.link_faces) != 1 or e.hide for e in edges) or any(v.hide for v in rail):
                raise E.Refuse('A chosen side already joins faces or is hidden. Choose the other side, or select the path before adding kerbs')
            points = [world[v] for v in rail]
            if any(E.flat(b-a).length <= eps for a, b in zip(points, points[1:])):
                raise E.Refuse('Seen from above, a side of the path has points on top of each other; Merge by Distance '
                               'or straighten that side first')
            signs = [R.cross(points[i], points[i+1], M @ e.link_faces[0].calc_center_median()) for i,e in enumerate(edges)]
            if any(abs(s) <= eps*eps for s in signs) or min(signs)*max(signs) <= 0:
                raise E.Refuse('The path changes sides along a rail. Correct the fold or choose the other Route Axis')
            sign = 1 if signs[0] > 0 else -1
            normals = E.mitre_normals(points, False)
            positions = [[p + normals[i]*(sign*self._bank_width*tile*k/self.divisions)
                          + E.UP*(self.rise*tile*k/self.divisions)
                          for k in range(self.divisions+1)] for i,p in enumerate(points)]
            for a,b in zip(positions, positions[1:]):
                for j in range(self.divisions):
                    quad = [a[j], a[j+1], b[j+1], b[j]]
                    turns = [R.cross(quad[k], quad[(k+1)%4], quad[(k+2)%4]) for k in range(4)]
                    if not (all(c > eps*eps for c in turns) or all(c < -eps*eps for c in turns)):
                        self._bank_fold = True
                        raise E.Refuse('The shoulder folds at a bend. Reduce Width per Side or soften the path bend')
                    polygons.append(quad)
            plans.append((rail, edges, positions))
        try:
            R.no_overlaps(polygons, eps, 'Shoulders overlap the path or each other. Reduce Width per Side or open out the bends')
        except E.Refuse:
            self._bank_fold = True
            raise
        made = []
        # a bank steeper than 45 degrees is textured as a wall is; seen from above (as a verge is), its texture
        # stretched three to eight times down the slope
        steep = abs(self.rise) > self._bank_width
        for rail, edges, positions in plans:
            new_rows = []
            for v, pp in zip(rail, positions):
                new = [bm.verts.new(inv @ p) for p in pp[1:]]
                # Vertex-domain Tint belongs to the original path too. Initialize
                # only new vertices; painting a whole face would overwrite the join.
                if paint.vert_col is not None:
                    for added in new:
                        added[paint.vert_col] = (paint.scale, paint.scale, paint.scale, 1)
                new_rows.append([v] + new)
            for i, (a,b) in enumerate(zip(new_rows, new_rows[1:])):
                example = edges[i].link_faces[0]
                for j in range(self.divisions):
                    quad = [a[j], a[j+1], b[j+1], b[j]]
                    pts = [M @ v.co for v in quad]
                    uvs = bank_uvs(pts, positions[i][0], positions[i+1][0], 1 if self.rise > 0 else -1, tile) \
                        if steep else paint.flat_uvs(pts)
                    f = paint.face(quad, self.surface, example, 1.0 if paint.loop_col is not None else None, uvs)
                    if f is None:
                        raise E.Refuse('A shoulder face could not be built; simplify the path boundary')
                    R.EF._orient_world(f, M, E.UP)
                    made.append(f)
        R.face_select(context, ob, bm, made)
        E.record(ob, 'path_shoulders', self)
        message = f'{len(made)} shoulder faces selected'
        if self._bank_width < self.width:
            self._said = ({'WARNING'}, f'{message}. Width held to {self._bank_width:g} tiles to keep the shoulders clear')
        else:
            self._said = ({'INFO'}, message)
        return {'FINISHED'}


class PS1_OT_path_width(bpy.types.Operator):
    """Widen or narrow a selected quad path, blending into its fixed end rows.
Attached vertices and connection ports stay fixed; a single attached side acts as
the anchor. Sideways banking, topology, materials, UVs and Tint are retained"""
    bl_idname = 'ps1.path_width'
    bl_label = 'Widen / Narrow Path'
    bl_options = {'REGISTER', 'UNDO'}
    mode: EnumProperty(name='Width', items=[('FACTOR', 'Scale Width', 'Multiply each row\'s present width'),
                        ('VALUE', 'Set Width', 'Set the plan width perpendicular to the current route at each interior row')], default='FACTOR')
    factor: FloatProperty(name='Width Factor', default=1.25, min=0.05, max=10.0,
                          description='Scale Width: the new width as a multiple of the old')
    width: FloatProperty(name='Width (tiles)', step=25, default=3.0, min=0.1, max=200.0, description='Set Width: the new width')
    blend: FloatProperty(name='Blend at Ends (tiles)', step=25, default=2.0, min=0, max=10000,
                         description='Ease the change over this distance at each end. The end rows always stay fixed')
    axis: EnumProperty(name='Route Axis', items=AXES, default='LONG')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'mode')
        lay.prop(self, 'factor' if self.mode == 'FACTOR' else 'width')
        lay.prop(self, 'blend')
        lay.prop(self, 'axis')
        lay.label(text='Ends, attached edges and ports stay fixed.', icon='LOCKED')

    @R.guarded
    def execute(self, context):
        ob, bm, M, t = mesh_context(context, deform=True)
        faces = E.selected_faces(bm)
        rows = R.strip_axes(faces, M)[self.axis == 'OTHER'][1]
        if len(rows) < 3:
            raise E.Refuse('Select at least three cross-sections; both end rows stay fixed')
        region = set(faces)
        coords = {v: M @ v.co for row in rows for v in row}
        validate_strip(faces, coords, t)
        centres = R.row_centres(rows, coords)
        widths = R.row_widths(rows, coords, centres, t)
        distances = E.cumulative([E.flat(p) for p in centres])
        if any(b-a <= t*1e-6 for a,b in zip(distances, distances[1:])):
            raise E.Refuse('Seen from above, two rows across the path sit on top of each other; select only the path '
                           'surface, or try the other Route Axis')
        locked = {v for v in coords if v.hide or any(f not in region for f in v.link_faces)
                  or any(not e.link_faces for e in v.link_edges)}
        weights = bm.verts.layers.deform.active
        ports = {g.index for g in ob.vertex_groups if g.name.startswith('port_')}
        if weights and ports:
            locked.update(v for v in coords if any(v[weights].get(i, 0) > .001 for i in ports))
        proposed = {v: p.copy() for v,p in coords.items()}
        pinned = 0
        for i, row in enumerate(rows[1:-1], 1):
            fixed = [v for v in row if v in locked]
            if fixed and (len(fixed) != 1 or fixed[0] not in (row[0], row[-1])):
                pinned += 1
                continue
            pivot = coords[fixed[0]] if fixed else centres[i]
            current = widths[i] * t
            if current <= t*1e-6:
                raise E.Refuse('A row across the path has no width (its two sides meet); pull them apart before '
                               'changing the width')
            amount = self.factor if self.mode == 'FACTOR' else self.width*t/current
            distance = min(distances[i], distances[-1]-distances[i])
            weight = smoothstep(distance / (self.blend*t)) if self.blend > 0 else 1.0
            scale = 1 + (amount-1)*weight
            for v in row:
                if v not in locked:
                    # Scale the full lateral offset, including its Z component,
                    # so the bank angle stays constant rather than flattening.
                    proposed[v] = pivot + (coords[v]-pivot)*scale
        validate_strip(faces, proposed, t)
        changed = [v for v in coords if (proposed[v]-coords[v]).length > t*1e-7]
        if not changed:
            raise E.Refuse('No width change is possible. Check the width value and select a strip with free interior rows')
        inv = M.inverted()
        for v in changed:
            v.co = inv @ proposed[v]
        E.finish(ob, bm)
        E.record(ob, 'path_width', self)
        self.report({'INFO'}, f'Changed {len(changed)} vertices; ends and attached vertices kept'
                    + (f'; {pinned} extra row(s) pinned by joins' if pinned else ''))
        return {'FINISHED'}


class PS1_OT_select_cave_surface(bpy.types.Operator):
    """Select visible floor, wall or ceiling faces by their world-space facing.
Hide other geometry first, or choose Selected Faces to filter a selected cave.
This is a direction selection, not automatic detection of cave membership"""
    bl_idname = 'ps1.select_cave_surface'
    bl_label = 'Select Cave Surface'
    bl_options = {'REGISTER', 'UNDO'}
    part: EnumProperty(name='Surface', items=[('FLOOR', 'Floor', 'Faces pointing upward'),
                        ('WALL', 'Walls', 'Faces between the floor and ceiling slope limits'),
                        ('CEILING', 'Ceiling', 'Faces pointing downward')], default='FLOOR')
    scope: EnumProperty(name='Look At', items=[('VISIBLE', 'Visible Faces', 'All visible faces of the active mesh'),
                         ('SELECTED', 'Selected Faces', 'Filter the current face selection')], default='VISIBLE')
    slope: FloatProperty(name='Floor / Ceiling Limit', subtype='ANGLE', default=math.radians(45),
                         min=math.radians(1), max=math.radians(89),
                         description='Largest angle from horizontal counted as a floor or ceiling')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @R.guarded
    def execute(self, context):
        ob, bm, M, t = mesh_context(context)
        visible = self.scope == 'VISIBLE'
        candidates = [f for f in bm.faces if not f.hide and (visible or f.select)]
        if not candidates:
            raise E.Refuse('No faces in this scope. Select faces first, or choose Visible Faces')
        normal_matrix = E.normal_matrix(M)
        limit = math.cos(self.slope)
        found = []
        for f in candidates:
            n = (normal_matrix @ f.normal).normalized()
            kind = 'FLOOR' if n.z >= limit else 'CEILING' if n.z <= -limit else 'WALL'
            if n.length > 0 and kind == self.part:
                found.append(f)
        R.face_select(context, ob, bm, found)
        self.report({'INFO'}, f'Selected {len(found)} {self.part.lower()} faces by direction; geometry unchanged')
        return {'FINISHED'}


def _on_face_boundary(point, face, world, eps):
    """Touching an adjoining floor edge is not a zero-height obstruction."""
    for edge in face.edges:
        a, b = (world[v] for v in edge.verts)
        delta = b-a
        u = min(1.0, max(0.0, (point-a).dot(delta)/max(delta.length_squared, 1e-30)))
        if (point-(a+delta*u)).length <= eps:
            return True
    return False


def _nearby(context, active, points, pad):
    """Evaluated nearby surfaces for the opt-in check. Keep the active edit cage separate."""
    from . import contract
    lower = [min(p[k] for p in points)-pad for k in range(3)]
    upper = [max(p[k] for p in points)+pad for k in range(3)]
    graph = context.evaluated_depsgraph_get()
    vertices, faces = [], []
    for obj in context.visible_objects:
        if obj == active or obj.type not in {'MESH', 'CURVE'} or contract.is_water_object(obj):
            continue
        ev = obj.evaluated_get(graph)
        matrix = ev.matrix_world
        corners = [matrix @ Vector(p) for p in ev.bound_box]
        if any(max(p[k] for p in corners)<lower[k] or min(p[k] for p in corners)>upper[k] for k in range(3)):
            continue
        try:
            mesh = ev.to_mesh()
            if mesh is None or not mesh.polygons:
                continue
            offset = len(vertices)
            vertices.extend(matrix @ v.co for v in mesh.vertices)
            faces.extend(tuple(offset+i for i in tri.vertices) for tri in mesh.loop_triangles
                         if not mesh.polygons[tri.polygon_index].hide)
        finally:
            ev.to_mesh_clear()
    return BVHTree.FromPolygons(vertices, faces, all_triangles=True) if faces else None


def _route_tree(bm, matrix):
    vertices = {v:i for i,v in enumerate(bm.verts)}
    flipped = matrix.to_3x3().determinant() < 0
    triangles = [tuple(vertices[l.vert] for l in (tri[::-1] if flipped else tri))
                 for tri in bm.calc_loop_triangles() if not tri[0].face.hide]
    if not triangles:
        raise E.Refuse('Select a path on a mesh with visible floor faces')
    return BVHTree.FromPolygons([matrix @ v.co for v in vertices], triangles, all_triangles=True)


def check_line(tree, points, tile, width, slope, headroom, spacing, nearby=None):
    """Sample a corridor in world space. Lengths in settings are in tiles."""
    half = width * tile * .5
    interval = spacing * tile
    eps = max(tile * 1.e-5, max(abs(p.z) for p in points) * 2**-22)
    sides = math.ceil(half/interval)
    tracks = 2*sides+1
    limit = math.cos(slope)
    bad = defaultdict(set)
    count = 0
    lowest = None
    trees = (tree, nearby) if nearby is not None else (tree,)
    for index,(a,b) in enumerate(zip(points, points[1:])):
        delta = b-a
        length = delta.xy.length
        if length <= eps:
            raise E.Refuse('Leave vertical and collapsed edges out of the centre line')
        if math.atan2(abs(delta.z), length)>slope+1.e-6:
            bad['steep'].add(index)
        side = Vector((-delta.y,delta.x,0.))/length
        n = max(1, math.ceil(delta.length/interval))
        count += (n+1)*tracks
        if count>100000:
            raise E.Refuse('More than 100,000 probes. Increase Sample Spacing or select a shorter path')
        previous = {}
        for i in range(n+1):
            mid = a.lerp(b,i/n)
            last = None
            for k in range(-sides,sides+1):
                offset = k*half/max(1,sides)
                p = mid+side*offset
                # Only the active floor can support the path. Never jump to
                # another storey or let a separate prop cover a hole.
                reach = min(.5*tile, abs(offset)*min(1.,math.tan(slope))) + 4*eps
                hit,normal,_,_ = tree.ray_cast(p+E.UP*reach,-E.UP,2*reach)
                if hit is None:
                    # A float32 ray exactly on an open boundary can miss from
                    # one direction. Retry just inside this segment's footprint.
                    inward = ((a+b)*.5-p).normalized()
                    hit,normal,_,_ = tree.ray_cast(p+inward*eps+E.UP*reach,-E.UP,2*reach)
                if hit is None:
                    bad['unsupported'].add(index)
                    last = None
                    previous.pop(k,None)
                    continue
                if normal.z < limit-1.e-6:
                    bad['steep or reversed'].add(index)
                for other in (last,previous.get(k)):
                    if other is None:
                        continue
                    diff = hit-other
                    if math.atan2(max(0.,abs(diff.z)-eps),diff.xy.length)>slope+1.e-6:
                        bad['height change'].add(index)
                    if headroom and diff.length>eps:
                        # A wall can fall between two vertical samples.
                        origin = other+E.UP*(.5*headroom*tile)
                        if any(t.ray_cast(origin,diff.normalized(),diff.length)[0] is not None for t in trees):
                            bad['blocked'].add(index)
                last = previous[k] = hit
                if headroom*tile>eps:
                    for t in trees:
                        top,_,_,_ = t.ray_cast(hit+E.UP*eps,E.UP,headroom*tile-eps)
                        if top is not None and top.z-hit.z < headroom*tile-eps:
                            bad['low headroom'].add(index)
                            clearance = (top.z-hit.z)/tile
                            lowest = clearance if lowest is None else min(lowest,clearance)
    return dict(bad=dict(bad), samples=count, lowest=lowest)


def _edge_path(bm, matrix):
    """Read a chain without welding imported triangles or bridging real gaps."""
    adjacent, by_pair = defaultdict(list), defaultdict(list)
    for edge in E.selected(bm, 'edges'):
        a, b = (tuple(v.co) for v in edge.verts)
        if a == b:
            raise E.Refuse('Leave collapsed edges out of the centre line')
        key = frozenset((a,b))
        if not by_pair[key]:
            adjacent[a].append(b)
            adjacent[b].append(a)
        by_pair[key].append(edge)
    ends = [p for p,others in adjacent.items() if len(others)==1]
    if not by_pair or len(ends) not in (0,2) or any(len(row)>2 for row in adjacent.values()):
        raise E.Refuse('Select one continuous chain or loop of floor edges without branches')
    start = min(ends or adjacent)
    points, groups = [matrix @ Vector(start)], []
    previous, point = None, start
    while True:
        options = [p for p in adjacent[point] if p!=previous]
        if not options:
            break
        next_point = min(options)
        groups.append(by_pair[frozenset((point,next_point))])
        points.append(matrix @ Vector(next_point))
        previous, point = point, next_point
        if point == start:
            break
    if len(groups)!=len(by_pair):
        raise E.Refuse('The path has disconnected sections. Select one continuous run of edges')
    return points, groups


def _check_edges(op, context, ob, bm, matrix, tile):
    points, groups = _edge_path(bm, matrix)
    extra = _nearby(context, ob, points, tile*(op.width/2+op.headroom+1)) if op.nearby and op.headroom else None
    result = check_line(_route_tree(bm,matrix), points, tile, op.width, op.slope, op.headroom, op.spacing, extra)
    problems = result['bad']
    found = set().union(*problems.values())
    if found and op.select_problems:
        edges = [e for i in sorted(found) for e in groups[i]]
        context.tool_settings.mesh_select_mode = (False,True,False)
        bm.select_mode = {'EDGE'}
        E.finish(ob,bm,select=edges)
    lines = [f"{len(found)} of {len(points)-1} edges flagged · {result['samples']} probes"]
    lines.extend(f'{key.title()} on {len(indices)}' for key,indices in problems.items())
    if result['lowest'] is not None:
        lines.append(f"Lowest obstruction {result['lowest']:.2f} tiles")
    lines.append('Includes nearby objects' if op.nearby and op.headroom else 'Active mesh only')
    op.result = '\n'.join(lines)
    op.report({'WARNING'} if found else {'INFO'}, ' · '.join(lines))
    return {'FINISHED'}


def route_clearance(bm, M, faces, rows, tile, minimum_width, maximum_slope, headroom, sample_spacing, cyclic=False, nearby=None):
    """Read-only analysis of the base edit mesh. Return face sets and measurements."""
    selected = set(faces)
    world = {v: M @ v.co for v in bm.verts}
    validate_strip(faces, world, tile)
    widths = R.row_widths(rows, world, R.row_centres(rows, world), tile, cyclic=cyclic)
    vertex_row = {v:i for i,row in enumerate(rows) for v in row}
    narrow = {f for f in faces if min(widths[vertex_row[v]] for v in f.verts) < minimum_width-1e-6}
    triangles = list(bm.calc_loop_triangles())
    eps = tile*1e-5
    # Do not spend or budget headroom samples when there is no nearby geometry
    # to hit. Narrow/slope checks still work on long outdoor paths.
    points = [world[v] for row in rows for v in row]
    # mathutils uses float32 coordinates: keep ray advances representable far
    # from the origin, rather than repeatedly hitting the same shared edge.
    eps = max(eps, max(abs(p.z) for p in points) * 2**-22)
    lo = Vector(tuple(min(p[k] for p in points)-eps for k in range(3)))
    hi = Vector(tuple(max(p[k] for p in points)+eps for k in range(3)))
    hi.z += headroom*tile
    verts = list(bm.verts)
    indices = {v:i for i,v in enumerate(verts)}
    obstacles, owners = [], []
    if headroom > 0:
        for tri in triangles:
            face = tri[0].face
            if face in selected or face.hide:
                continue
            pp = [world[lp.vert] for lp in tri]
            if any(max(p[k] for p in pp)<lo[k] or min(p[k] for p in pp)>hi[k] for k in range(3)):
                continue
            obstacles.append(tuple(indices[lp.vert] for lp in tri))
            owners.append(face)
    tree = BVHTree.FromPolygons([world[v] for v in verts], obstacles, all_triangles=True) if obstacles else None
    steep = set()
    angles = []
    samples = []
    spacing = sample_spacing*tile
    sample_count = 0
    for tri in triangles:
        face = tri[0].face
        if face not in selected:
            continue
        pts = [world[lp.vert] for lp in tri]
        normal = (pts[1]-pts[0]).cross(pts[2]-pts[0])
        if normal.length <= tile*tile*1e-10:
            raise E.Refuse('A selected face is squashed flat (it has no area); Merge by Distance or delete it, then '
                           'check again')
        angle = math.acos(min(1.0, abs(normal.normalized().z)))
        angles.append(angle)
        if angle > maximum_slope+1e-6:
            steep.add(face)
        if tree is not None or (nearby is not None and headroom > 0):
            n = max(1, math.ceil(max((pts[(k+1)%3]-pts[k]).length for k in range(3))/spacing))
            sample_count += (n+1)*(n+2)//2 + 1
            if sample_count > 100000:
                raise E.Refuse('More than 100,000 headroom samples; increase Sample Spacing or select a smaller section')
            samples.append((face, pts, n))
    low = set()
    hits = []
    for face, pts, n in samples:
        samples_here = ((pts[0]+pts[1]+pts[2])/3,)
        grid = (pts[0]+(pts[1]-pts[0])*(i/n)+(pts[2]-pts[0])*(j/n)
                for i in range(n+1) for j in range(n+1-i))
        for p in chain(samples_here, grid):
            if nearby is not None and headroom*tile>eps:
                roof = nearby.ray_cast(p+E.UP*eps, E.UP, headroom*tile-eps)[0]
                if roof is not None and roof.z-p.z < headroom*tile-eps:
                    low.add(face)
                    hits.append((roof.z-p.z)/tile)
            if tree is None:
                continue
            origin = p-E.UP*eps
            for _advance in range(8):
                if origin.z >= p.z+headroom*tile:
                    break
                hit, _normal, index, distance = tree.ray_cast(origin, E.UP, p.z+headroom*tile-origin.z)
                if hit is None:
                    break
                clearance = hit.z-p.z
                if clearance <= 2*eps and _on_face_boundary(hit, owners[index], world, 3*eps):
                    # Continue beyond a shared edge so a real ceiling above that
                    # same point is still checked.
                    origin = hit+E.UP*(3*eps)
                    continue
                if clearance < headroom*tile-eps:
                    low.add(face)
                    hits.append(max(0.0, clearance)/tile)
                break
            else:
                # Repeated coincident contacts are ambiguous, not a clear route.
                low.add(face)
                hits.append(0.0)
    return dict(narrow=narrow, steep=steep, low=low, min_width=min(widths), max_slope=max(angles),
                low_headroom=min(hits) if hits else None, samples=sample_count)


class PS1_OT_check_route_clearance(bpy.types.Operator):
    """Check a quad strip or a centre line of edges, including on triangle floors.
Optionally sample other visible meshes and curves for obstructions. The active floor uses its edit mesh"""
    bl_idname = 'ps1.check_route_clearance'
    bl_label = 'Check Route Clearance'
    bl_options = {'REGISTER', 'UNDO'}
    width: FloatProperty(name='Minimum Width (tiles)', step=25, default=2, min=0, max=200,
                         description='Required width across the path. Edge mode checks half on each side. Zero samples the centre only')
    slope: FloatProperty(name='Maximum Slope', subtype='ANGLE', default=math.radians(35), min=0, max=math.pi/2,
                         description='A surface steeper than this is reported')
    headroom: FloatProperty(name='Headroom (tiles)', step=25, default=2, min=0, max=200,
                            description='Required free height in tiles. Zero disables overhead and wall sampling')
    spacing: FloatProperty(name='Sample Spacing (tiles)', step=25, default=.5, min=.1, max=20,
                           description='Maximum probe interval in tiles. Decrease it to catch smaller gaps and low obstacles')
    axis: EnumProperty(name='Route Axis', items=AXES, default='LONG',
                       description='Direction along an open patch. A closed circuit always follows the ring')
    nearby: BoolProperty(name='Include Nearby Objects', default=False,
                         description='Check overhead clearance against other visible evaluated meshes and curves. Water objects are skipped')
    select_problems: BoolProperty(name='Select Problems', default=True,
                                  description='Select the faces or edges flagged by this check; keep the original selection when none are found')
    result: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        for key in ('width','slope','headroom','spacing','axis','nearby','select_problems'):
            self.layout.prop(self, key)
        self.layout.label(text='Edges follow the centre line. Faces use Route Axis.', icon='INFO')
        if self.result:
            for line in self.result.split('\n'):
                self.layout.label(text=line)

    def invoke(self, context, event):
        self.result = ''
        return context.window_manager.invoke_props_dialog(self, width=410)

    @R.guarded
    def execute(self, context):
        ob, bm, M, t = mesh_context(context)
        self.result = ''
        faces = E.selected_faces(bm)
        if not faces:
            return _check_edges(self,context,ob,bm,M,t)
        rows, cyclic = R.route_rows(faces, M, self.axis)
        extra = _nearby(context,ob,[M @ v.co for f in faces for v in f.verts],t*(1+self.headroom)) if self.nearby and self.headroom else None
        result = route_clearance(bm, M, faces, rows, t, self.width, self.slope, self.headroom, self.spacing, cyclic=cyclic, nearby=extra)
        bad = result['narrow'] | result['steep'] | result['low']
        counts = f"{len(result['narrow'])} narrow, {len(result['steep'])} steep, {len(result['low'])} low-headroom faces"
        measured = f"Min width {result['min_width']:.2f} tiles; max slope {math.degrees(result['max_slope']):.1f} degrees"
        self.result = counts+'\n'+measured
        if result['low_headroom'] is not None:
            self.result += f"\nLowest sampled obstruction: {result['low_headroom']:.2f} tiles"
        if bad and self.select_problems:
            R.face_select(context, ob, bm, bad)
        self.report({'INFO'}, counts+' · '+measured+(' · nearby objects included' if self.nearby and self.headroom else ' · active mesh only'))
        return {'FINISHED'}


CLASSES = (PS1_OT_path_shoulders, PS1_OT_path_width, PS1_OT_select_cave_surface, PS1_OT_check_route_clearance)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
