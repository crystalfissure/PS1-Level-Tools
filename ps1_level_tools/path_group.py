# SPDX-License-Identifier: GPL-3.0-or-later
"""The PS1 Path geometry nodes (Path, Ledge, Trough, Tube, Track; the river, the garden wall and the banked track use it
too, the track leaning into its bends): the group, its surface roles, and adding it to a curve."""
import math

import bpy
from bpy.props import StringProperty
from . import contract
from .core_mesh import _activate, _cursor_matrix, _link, _to_object_mode, ensure_preview_material
from .core_nodes import (_NB, _capture, _iface_identifier, _iface_input, _iface_panel, _named_socket,
                         _set_menu_or_prop, _socket_by_identifier, captures_wired, gn_get, ps1_modifier_ui)
from .core_settings import tile_size
from .package import core


PATH_GROUP = "PS1 Path"
PATH_GROUP_VERSION = 14  # 14: Fill Caps closes a Ledge's open ends with walls (_ledge_end_walls); 13: a path a
                         # whole number of rows long has that many rows (ROW_NUDGE), walls a hair
                         # over whole courses keep them (COURSE_SLACK); 12: the Track profile and Bank Into Bends
                         # (_track_and_banking); 11: gentle sharp guide corners mitred when their mitre reaches a
                         # quarter of a row; 10: rows held onto a corner
                         # outward from it only; 9: a ring on every sharp corner, tight smooth bends made sharp; 8:
                         # sharp corners mitred (_mitre_sharp_corners); 7: Material, Top Role and Side Role (paths
                         # on the atlas); 6: neutral Tint output; 5: Tint input. Existing socket identifiers stay in
                         # place.
# Each profile's surface roles (faces facing up, the rest) for a new path: a path is paved, a ledge or garden wall
# grassed on top, a riverbed shore; walls and banks rock. A river's water is water (live_curves_ops).
PATH_ROLES = {"Flat": ("paving", "rock"), "Ledge": ("grass", "rock"), "Trough": ("shore", "rock"),
              "Tube": ("rock", "rock"), "Custom": ("grass", "rock"), "Track": ("paving", "rock")}
PATH_PROFILES = ("Flat", "Ledge", "Trough", "Tube", "Custom", "Track")
BANK_SIDE = -1.0         # (version 12) the way a lean turns the cross-section that raises the outside of a bend
# (version 13) Resample Curve's Length mode makes a spline's length over the row length, rounded down in single
# precision, plus one points: an open path that many rows, a closed loop one more. So a path a whole number of rows
# long could come out a row short (an L of whole tiles, 10 tiles at 1-tile rows: 9 rows of 1.11 tiles, as the length
# came out a hair under) and a loop a row long (16 rows read from a ring: 17 of 0.94, as it came out a hair over). The
# rows are resampled this share of a row shorter on an open path and longer round a loop, so either has the whole
# number of rows; elsewhere the count is as before, and the rows are still spread evenly over the whole length.
ROW_NUDGE = 1e-5
# (version 13) A wall, bank or skirt this share of a row taller than whole courses keeps whole courses (each a hair
# taller), not one more a sliver tall: rows a hair shorter than its height, as a bend's or a strip read from a level
# give, split a 1-tile bank on 1-tile rows into two half courses.
COURSE_SLACK = 0.05


def build_path_group(tile=2.048):
    """A new Path group whose defaults suit this tile size: appended from the cache (node_cache), else built."""
    from . import node_cache
    # the tile size is in the built defaults, so it is in the cache's name: 2.048 is 204800e00, 0.5 is 500000em01
    size = f'{tile:.5e}'.replace('.', '').replace('+', '').replace('-', 'm')
    return node_cache.built(PATH_GROUP, lambda ng: _build_path(ng, tile), f'path_{size}_{PATH_GROUP_VERSION}',
                            accept=lambda ng: ng.get("ps1_version") == PATH_GROUP_VERSION and captures_wired(ng))


def _build_path(ng, tile):
    ng["ps1_version"] = PATH_GROUP_VERSION
    ng.is_modifier = True
    big = 1000.0 * tile
    ng.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    ng.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    # The modifier shows the inputs in these panels; each is made right before its inputs, in the order shown.
    panel = _iface_panel(ng, "Shape", "The cross-section of the path and how wide and tall it is")
    prof_sock = _iface_input(ng, "Profile", 'NodeSocketMenu', parent=panel,
                             desc="Cross-section: Flat path, raised Ledge, Trough/riverbed, Tube, or Custom curve")
    prof_sock.menu_expanded = True          # Blender 5.2: the five profiles as a row of buttons, as the sidebar shows them
    _iface_input(ng, "Width", 'NodeSocketFloat', 2.0 * tile, 0.0, big, "Path width (tube diameter)", parent=panel)
    _iface_input(ng, "Height", 'NodeSocketFloat', 1.0 * tile, 0.0, big,
                 "Ledge wall drop / trough bank height / track skirt below its floor", parent=panel)
    _iface_input(ng, "Tube Sides", 'NodeSocketInt', 6, 3, 64, parent=panel)
    _iface_input(ng, "Custom Profile", 'NodeSocketObject', parent=panel,
                 desc="Curve (or edge mesh) drawn left-to-right, up = +Z (front view) or +Y (top view)")
    _iface_input(ng, "Fill Caps", 'NodeSocketBool', False,
                 desc="Close the path's open ends: a Ledge's with a wall down to its foot (a face for each strip of its "
                      "top and course of its walls), a Tube's or a closed Custom profile's with one face",
                 parent=panel)
    panel = _iface_panel(ng, "Rows", "How the path is cut into strips across and rings along it")
    _iface_input(ng, "Segment Length", 'NodeSocketFloat', 1.0 * tile, 0.001, big,
                 "Target distance between rings. An automatic trough may shorten rows to match its narrow bed",
                 parent=panel)
    _iface_input(ng, "Width Segments", 'NodeSocketInt', 0, 0, 64,
                 "0: balance cuts against Segment Length and actual floor width. Positive values: manual strips across",
                 parent=panel)
    _iface_input(ng, "Wall Courses", 'NodeSocketBool', True,
                 "Split ledge walls and trough banks into rows about one Segment Length tall, "
                 "so tall faces become square-ish panels", parent=panel)
    panel = _iface_panel(ng, "Ground Drop", "Drop the path onto the surface of another object", True)
    _iface_input(ng, "Ground", 'NodeSocketObject', desc="Drop the path onto this object's surface", parent=panel)
    _iface_input(ng, "Ground Offset", 'NodeSocketFloat', 0.0, -big, big, parent=panel)
    _iface_input(ng, "Ground Search Height", 'NodeSocketFloat', 12.0 * tile, 0.0, big,
                 "Rays start this far above the path when dropping onto the ground", parent=panel)
    panel = _iface_panel(ng, "Finish", "Shading, texture tile and merging of nearby points", True)
    _iface_input(ng, "Smooth Shading", 'NodeSocketBool', False, parent=panel)
    _iface_input(ng, "UV Tile Size", 'NodeSocketFloat', 1.0 * tile, 1e-6, big, "Scene units per texture repeat",
                 parent=panel)
    _iface_input(ng, "Merge Distance", 'NodeSocketFloat', 1e-4 * tile, 0.0, big, parent=panel)
    _iface_input(ng, "Tint", 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0),
                 desc="Base vertex colour (0.5 grey is neutral in PS1 encoding), lit 0.7 on the sides up to 1.0 on "
                      "level tops", parent=panel)

    b = _NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode or
    # Scale socket in the middle of Resample Curve, Curve to Mesh and Merge by Distance). Three cases need a word: the
    # Profile menu's item inputs are named as PATH_PROFILES names them; a Mix node keeps one 'Factor', 'A', 'B' and
    # 'Result' available for its data type, so those names are unambiguous; and Set Shade Smooth's geometry socket is
    # called 'Mesh' in 5.2, but its identifier, 'Geometry', is the key that finds it.
    gi = b.node('NodeGroupInput', (-1800, 0))
    go = b.node('NodeGroupOutput', (1500, 0))
    I = gi.outputs

    # A trough can have a much narrower bed than its outer bank width. In auto mode
    # also shorten its rows to the realised bed-cell width; positive manual column
    # counts retain the requested spacing. Limit the reduction to four times the
    # requested row density, so an almost closed bed cannot explode the mesh.
    target_spacing = b.math('MAXIMUM', I['Segment Length'], 0.0001)
    auto_bank = b.math('MINIMUM', I['Height'], b.math('MULTIPLY', I['Width'], 0.4))
    bed_width = b.math('MAXIMUM', b.math('SUBTRACT', I['Width'],
                       b.math('MULTIPLY', auto_bank, 2.0)), 0.0001)
    bed_columns = b.math('MAXIMUM', b.math('ROUND', b.math('DIVIDE', bed_width, target_spacing)), 1.0)
    bed_cell = b.math('DIVIDE', bed_width, bed_columns)
    bed_spacing = b.math('MINIMUM', target_spacing, b.math('MAXIMUM', bed_cell,
                         b.math('MULTIPLY', target_spacing, 0.25)))
    trough_spacing = b.node('GeometryNodeSwitch', (-1700, 1000), input_type='FLOAT')
    b.feed(trough_spacing.inputs['Switch'], b.math('GREATER_THAN', I['Width Segments'], 0))
    b.feed(trough_spacing.inputs['False'], bed_spacing)
    b.feed(trough_spacing.inputs['True'], I['Segment Length'])

    # --- path curve: drop zero-length splines, Z-up normals, chunky resample, drop to ground
    slen = b.node('GeometryNodeSplineLength', (-1700, 450))
    tiny = b.math('LESS_THAN', slen.outputs['Length'], 1e-6 * tile, (-1550, 450))
    clean = b.node('GeometryNodeDeleteGeometry', (-1500, 300), label="Drop zero-length splines", domain='CURVE')
    b.feed(clean.inputs['Geometry'], I['Geometry'])
    b.feed(clean.inputs['Selection'], tiny)

    normal = b.node('GeometryNodeSetCurveNormal', (-1300, 300))
    _set_menu_or_prop(normal, 'Mode', 'Z Up', 'mode', 'Z_UP')
    b.feed(normal.inputs['Curve'], clean.outputs['Geometry'])

    resample = b.node('GeometryNodeResampleCurve', (-1100, 300))
    b.feed(resample.inputs['Curve'], normal.outputs['Curve'])
    _set_menu_or_prop(resample, 'Mode', 'Length', 'mode', 'LENGTH')
    resample.keep_last_segment = True
    b.feed(resample.inputs['Length'], I['Segment Length'])

    ground = b.node('GeometryNodeObjectInfo', (-1100, 600), label="Ground", transform_space='RELATIVE')
    b.feed(ground.inputs['Object'], I['Ground'])
    pos = b.node('GeometryNodeInputPosition', (-1100, 750))
    lift = b.xyz(0.0, 0.0, I['Ground Search Height'], (-1100, 850))
    src = b.vmath('ADD', pos.outputs['Position'], lift, (-900, 800))
    ray = b.node('GeometryNodeRaycast', (-700, 650))
    b.feed(ray.inputs['Target Geometry'], ground.outputs['Geometry'])
    b.feed(ray.inputs['Source Position'], src)
    ray.inputs['Ray Direction'].default_value = (0.0, 0.0, -1.0)
    ray.inputs['Ray Length'].default_value = 1e7 * max(tile, 1e-3)
    off = b.xyz(0.0, 0.0, I['Ground Offset'], (-700, 850))
    hit = b.vmath('ADD', ray.outputs['Hit Position'], off, (-500, 750))
    drop = b.node('GeometryNodeSetPosition', (-300, 300), label="Drop to Ground")
    b.feed(drop.inputs['Selection'], ray.outputs['Is Hit'])
    b.feed(drop.inputs['Position'], hit)

    path_param = b.node('GeometryNodeSplineParameter', (-300, 450))
    path_geo, path_cap = _capture(b, (-100, 300), drop.outputs['Geometry'], [("V", path_param.outputs['Length'])], label="Path V")

    # --- profiles (profile X = sideways, profile -Y = up)
    hw = b.math('MULTIPLY', I['Width'], 0.5, (-1300, -200))
    nhw = b.math('MULTIPLY', I['Width'], -0.5, (-1300, -300))
    def floor_points(width):
        auto = b.math('MAXIMUM', b.math('ROUND', b.math('DIVIDE', width,
                      b.math('MAXIMUM', I['Segment Length'], 0.0001))), 1.0)
        manual = b.node('GeometryNodeSwitch', (-1300, -400), input_type='INT')
        b.feed(manual.inputs['Switch'], b.math('GREATER_THAN', I['Width Segments'], 0))
        b.feed(manual.inputs['False'], auto)
        b.feed(manual.inputs['True'], I['Width Segments'])
        return b.math('ADD', manual.outputs['Output'], 1.0)
    segs = floor_points(I['Width'])
    h = I['Height']
    nh = b.math('MULTIPLY', I['Height'], -1.0, (-1300, -500))
    # wall courses: rows about one Segment Length tall (at least one; version 13: COURSE_SLACK)
    rows = b.math('MAXIMUM', b.math('CEIL', b.math('SUBTRACT', b.math('DIVIDE', I['Height'], I['Segment Length'],
                                                                     (-1500, -650)), COURSE_SLACK, (-1450, -700)),
                                    0.0, (-1400, -650)), 1.0, (-1300, -650))
    course_n = b.math('ADD', rows, 1.0, (-1200, -650))
    one_row = 2.0
    sw = b.node('GeometryNodeSwitch', (-1100, -650), input_type='INT')
    b.feed(sw.inputs['Switch'], I['Wall Courses'])
    b.feed(sw.inputs['False'], int(one_row))
    b.feed(sw.inputs['True'], course_n)
    wall_pts = sw.outputs['Output']

    # Flat
    flat = b.resample_count(b.line(b.xyz(nhw, 0, 0, (-1100, -150)), b.xyz(hw, 0, 0, (-1100, -250)),
                                   (-900, -200)), segs, (-700, -200))
    # Ledge = flat top + walls dropping down each side, cut into courses
    l_left = b.resample_count(b.line(b.xyz(nhw, h, 0, (-1100, -400)), b.xyz(nhw, 0, 0, (-1100, -480)),
                                     (-900, -420)), wall_pts, (-750, -420))
    l_right = b.resample_count(b.line(b.xyz(hw, 0, 0, (-1100, -560)), b.xyz(hw, h, 0, (-1100, -640)),
                                      (-900, -580)), wall_pts, (-750, -580))
    # (version 14) each of a ledge's points knows its place for the end walls (_ledge_end_walls): its index along its
    # part, and the part: 1 the left wall from its foot up, 2 the top from the left, 3 the right wall from the top down
    index = b.node('GeometryNodeInputIndex', (-750, -330)).outputs['Index']
    ledge = b.join([_store(b, part, LEDGE_PLACE, 'FLOAT_VECTOR', b.xyz(index, float(k + 1), 0.0, (-700, -330 - 40 * k)),
                           (-620, -420 - 80 * k)) for k, part in enumerate((l_left, flat, l_right))], (-500, -450))
    # Trough = banks sloping up + subdivided bed
    bank = b.math('MINIMUM', I['Height'], b.math('MULTIPLY', I['Width'], 0.4, (-1300, -800)), (-1100, -800))
    in_l = b.math('ADD', nhw, bank, (-1100, -870))
    in_r = b.math('SUBTRACT', hw, bank, (-1100, -950))
    t_left = b.resample_count(b.line(b.xyz(nhw, nh, 0, (-900, -800)), b.xyz(in_l, 0, 0, (-900, -880)),
                                     (-700, -820)), wall_pts, (-550, -820))
    bed_points = floor_points(b.math('SUBTRACT', in_r, in_l))
    t_bed = b.resample_count(b.line(b.xyz(in_l, 0, 0, (-900, -960)), b.xyz(in_r, 0, 0, (-900, -1040)),
                                    (-700, -980)), bed_points, (-500, -980))
    t_right = b.resample_count(b.line(b.xyz(in_r, 0, 0, (-900, -1120)), b.xyz(hw, nh, 0, (-900, -1200)),
                                      (-700, -1140)), wall_pts, (-550, -1140))
    trough = b.join([t_left, t_bed, t_right], (-300, -950))
    # Tube
    circle = b.node('GeometryNodeCurvePrimitiveCircle', (-700, -1300), mode='RADIUS')
    b.feed(circle.inputs['Resolution'], I['Tube Sides'])
    b.feed(circle.inputs['Radius'], hw)
    # Custom: object in its own space, (x, y+z) -> (x, -(y+z)) so up is up
    cust = b.node('GeometryNodeObjectInfo', (-1100, -1500), label="Custom Profile", transform_space='ORIGINAL')
    b.feed(cust.inputs['Object'], I['Custom Profile'])
    m2c = b.node('GeometryNodeMeshToCurve', (-900, -1450))
    b.feed(m2c.inputs['Mesh'], cust.outputs['Geometry'])
    cust_all = b.join([m2c.outputs['Curve'], cust.outputs['Geometry']], (-700, -1500))
    cpos = b.node('GeometryNodeInputPosition', (-900, -1650))
    csep = b.node('ShaderNodeSeparateXYZ', (-700, -1650))
    b.feed(csep.inputs['Vector'], cpos.outputs['Position'])
    cup = b.math('ADD', csep.outputs['Y'], csep.outputs['Z'], (-500, -1650))
    cnew = b.xyz(csep.outputs['X'], b.math('MULTIPLY', cup, -1.0, (-500, -1750)), 0.0, (-300, -1650))
    cset = b.node('GeometryNodeSetPosition', (-300, -1500))
    b.feed(cset.inputs['Geometry'], cust_all)
    b.feed(cset.inputs['Position'], cnew)
    # no custom object picked yet -> fall back to Flat so the path never vanishes
    csize = b.node('GeometryNodeAttributeDomainSize', (-100, -1650), component='CURVE')
    b.feed(csize.inputs['Geometry'], cset.outputs['Geometry'])
    chas = b.math('GREATER_THAN', csize.outputs['Point Count'], 1.0, (100, -1650))
    cswitch = b.node('GeometryNodeSwitch', (100, -1500), input_type='GEOMETRY')
    b.feed(cswitch.inputs['Switch'], chas)
    b.feed(cswitch.inputs['False'], flat)
    b.feed(cswitch.inputs['True'], cset.outputs['Geometry'])

    menu = b.node('GeometryNodeMenuSwitch', (0, -600), label="Profile")
    menu.data_type = 'GEOMETRY'
    menu.enum_items.clear()
    for name in PATH_PROFILES:
        menu.enum_items.new(name)
    b.feed(menu.inputs['Menu'], I['Profile'])
    row_sizes = {}
    for k, sock in enumerate((flat, ledge, trough, circle.outputs['Curve'], cswitch.outputs['Output'], None)):
        # One menu defines both the selected cross-section and its target row size: separate Menu Switch nodes
        # were not able to share one menu input in Blender 4.4.
        row_size = b.node('GeometryNodeStoreNamedAttribute', (-100, -600-k*150),
                          data_type='FLOAT', domain='POINT')
        if sock is not None:                # the Track's (version 12) is made once its Lip Height input is
            b.feed(row_size.inputs['Geometry'], sock)
        row_sizes[PATH_PROFILES[k]] = row_size
        row_size.inputs['Name'].default_value = '_ps1_path_row_spacing'
        b.feed(row_size.inputs['Value'], trough_spacing.outputs['Output'] if PATH_PROFILES[k] == 'Trough' else I['Segment Length'])
        b.feed(menu.inputs[PATH_PROFILES[k]], row_size.outputs['Geometry'])
    prof_sock.default_value = 'Flat'

    row_attribute = b.node('GeometryNodeInputNamedAttribute', (0, -1850), data_type='FLOAT')
    row_attribute.inputs['Name'].default_value = '_ps1_path_row_spacing'
    selected_spacing = b.node('GeometryNodeSampleIndex', (200, -1850), data_type='FLOAT', domain='POINT')
    b.feed(selected_spacing.inputs['Geometry'], menu.outputs['Output'])
    b.feed(selected_spacing.inputs['Value'], row_attribute.outputs['Attribute'])
    selected_spacing.inputs['Index'].default_value = 0
    row_spacing = selected_spacing.outputs['Value']
    loop = b.node('GeometryNodeInputSplineCyclic', (200, -2150)).outputs['Cyclic']            # version 13
    nudge = b.math('ADD', 1.0 - ROW_NUDGE, b.math('MULTIPLY', loop, 2.0 * ROW_NUDGE, (300, -2150)), (450, -2050))
    b.feed(resample.inputs['Length'], b.math('MULTIPLY', row_spacing, nudge, (600, -1850)))
    clean_profile = b.node('GeometryNodeRemoveAttribute', (200, -1650))
    b.feed(clean_profile.inputs['Geometry'], menu.outputs['Output'])
    clean_profile.inputs['Name'].default_value = '_ps1_path_row_spacing'
    # version 9: the corners and tight bends need the row spacing and the cross-section's reach, known only here
    sideways = b.node('ShaderNodeSeparateXYZ', (200, -2000))
    b.feed(sideways.inputs['Vector'], b.node('GeometryNodeInputPosition', (0, -2000)).outputs['Position'])
    widest = b.node('GeometryNodeAttributeStatistic', (400, -2000), data_type='FLOAT', domain='POINT')
    b.feed(widest.inputs['Geometry'], clean_profile.outputs['Geometry'])
    b.feed(_named_socket(widest.inputs, 'Attribute', widest), b.math('ABSOLUTE', sideways.outputs['X']))
    b.feed(drop.inputs['Geometry'], _rings_on_sharp_corners(b, normal.outputs['Curve'], resample,
                                                            _named_socket(widest.outputs, 'Max', widest), row_spacing))

    prof_param = b.node('GeometryNodeSplineParameter', (0, -800))
    prof_geo, prof_cap = _capture(b, (200, -600), clean_profile.outputs['Geometry'], [("U", prof_param.outputs['Length'])],
                                  label="Profile U")

    # --- sweep (curve radius, Alt+S, scales the profile)
    radius = b.node('GeometryNodeInputRadius', (200, 100))
    c2m = b.node('GeometryNodeCurveToMesh', (450, 200))
    b.feed(c2m.inputs['Curve'], path_geo)
    b.feed(c2m.inputs['Profile Curve'], prof_geo)
    b.feed(c2m.inputs['Scale'], radius.outputs['Radius'])
    b.feed(c2m.inputs['Fill Caps'], I['Fill Caps'])

    mitred = _mitre_sharp_corners(b, path_geo, c2m, selected_spacing.outputs['Value'])

    # --- UVs (stored per corner BEFORE merging so seams stay sharp)
    u = b.math('DIVIDE', prof_cap["U"], I['UV Tile Size'], (450, -100))
    v = b.math('DIVIDE', path_cap["V"], I['UV Tile Size'], (450, -200))
    uv = b.node('GeometryNodeStoreNamedAttribute', (700, 200), label="UVMap",
                data_type='FLOAT2', domain='CORNER')
    uv.inputs['Name'].default_value = "UVMap"
    b.feed(uv.inputs['Geometry'], mitred)
    b.feed(uv.inputs['Value'], b.xyz(u, v, 0.0, (600, -150)))

    # (version 14) Fill Caps on a Ledge: walls across its open ends
    walls = _ledge_end_walls(b, I, mitred, segs, wall_pts, clean_profile.outputs['Geometry'])
    merge = b.node('GeometryNodeMergeByDistance', (900, 200))
    b.feed(merge.inputs['Geometry'], b.join([_forget(b, uv.outputs['Geometry'], (LEDGE_PLACE,), (750, 350)), walls],
                                            (850, 300)))
    b.feed(merge.inputs['Distance'], I['Merge Distance'])
    shade = b.node('GeometryNodeSetShadeSmooth', (1100, 200))
    b.feed(shade.inputs['Geometry'], merge.outputs['Geometry'])
    b.feed(shade.inputs['Shade Smooth'], I['Smooth Shading'])

    # --- Tint per corner (version 5), as the spline Wall, Cliff and Mountain write it: the Tint input times a
    # gentle light by face slope, 0.7 on the sides up to 1.0 on level tops. Without it a path exported or baked
    # had no Tint layer at all (black through a x2 material, white in Unreal).
    face_z = b.node('GeometryNodeFieldOnDomain', (1100, -150), data_type='FLOAT', domain='FACE')
    nxyz = b.node('ShaderNodeSeparateXYZ', (900, -150))
    b.feed(nxyz.inputs['Vector'], b.node('GeometryNodeInputNormal', (700, -150)).outputs['Normal'])
    b.feed(face_z.inputs['Value'], nxyz.outputs['Z'])
    light = b.math('ADD', 0.7, b.math('MULTIPLY', 0.3, b.math('MAXIMUM', face_z.outputs['Value'], 0.0, (1200, -250)),
                                       (1250, -250)), (1300, -250))
    grey = b.node('FunctionNodeCombineColor', (1350, -150))
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(grey.inputs[channel], light)
    grey.inputs['Alpha'].default_value = 1.0
    lit = b.node('ShaderNodeMix', (1400, -50), data_type='RGBA', blend_type='MULTIPLY')
    lit.inputs['Factor'].default_value = 1.0
    b.feed(lit.inputs['A'], I['Tint'])
    b.feed(lit.inputs['B'], grey.outputs['Color'])
    tint = b.node('GeometryNodeStoreNamedAttribute', (1300, 200), label="Tint", data_type='FLOAT_COLOR',
                  domain='CORNER')
    tint.inputs['Name'].default_value = "Tint"
    b.feed(tint.inputs['Geometry'], shade.outputs['Geometry'])
    b.feed(tint.inputs['Value'], lit.outputs['Result'])
    go.location = (1500, 200)
    b.feed(go.inputs['Geometry'], tint.outputs['Geometry'])
    from . import node_cache
    node_cache.neutral_tint_output(ng)
    # --- version 7: the material and the surface roles every other live piece has, so a path goes on the atlas (each
    # face on its role's tile or the Default Tile). Made last, so every older input keeps its identifier and a modifier
    # switched to this group keeps its values; put in before the output, after the neutral Tint.
    finish = next(i for i in ng.interface.items_tree if i.item_type == 'PANEL' and i.name == 'Finish')
    finish.description = "Material and surface roles, shading, texture tile and merging of nearby points"
    _iface_input(ng, "Material", 'NodeSocketMaterial', parent=finish,
                 desc="The material on every face. A new path gets the scene's Atlas Material (each face on one tile "
                      "of it) or the greybox preview; Convert to One Atlas switches it to the atlas")
    last = len(contract.ROLES) - 1
    roles = ', '.join(f'{i} {name}' for i, name in enumerate(contract.ROLES))
    _iface_input(ng, "Top Role", 'NodeSocketInt', contract.ROLES.index('paving'), 0, last,
                 f"Surface role of the faces facing up ({roles})", parent=finish)
    _iface_input(ng, "Side Role", 'NodeSocketInt', contract.ROLES.index('rock'), 0, last,
                 "Surface role of every other face: ledge walls, trough banks, tube sides", parent=finish)
    link = go.inputs['Geometry'].links[0]
    source = link.from_socket
    ng.links.remove(link)
    up = b.math('GREATER_THAN', face_z.outputs['Value'], 0.7, (1500, -300))
    role = b.node('GeometryNodeSwitch', (1600, -300), input_type='INT')
    b.feed(role.inputs['Switch'], up)
    b.feed(role.inputs['False'], gi.outputs['Side Role'])
    b.feed(role.inputs['True'], gi.outputs['Top Role'])
    store = b.node('GeometryNodeStoreNamedAttribute', (1700, 200), label="Surface roles", data_type='INT',
                   domain='FACE')
    store.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(store.inputs['Geometry'], source)
    b.feed(store.inputs['Value'], role.outputs['Output'])
    material = b.node('GeometryNodeSetMaterial', (1900, 200))
    b.feed(material.inputs['Geometry'], store.outputs['Geometry'])
    b.feed(material.inputs['Material'], gi.outputs['Material'])
    go.location = (2100, 200)
    b.feed(go.inputs['Geometry'], material.outputs['Geometry'])
    _track_and_banking(b, ng, gi, tile, big, floor_points, row_sizes['Track'], path_geo,
                       selected_spacing.outputs['Value'])


def _track_and_banking(b, ng, gi, tile, big, floor_points, track_row, path_geo, row):
    """Version 12: the Track profile and Bank Into Bends, made last (as version 7's inputs) so every older input keeps
    its identifier and a modifier moved onto this group keeps its values. With Bank Into Bends off (as every path made
    before has it) the path is built exactly as before."""
    items = ng.interface.items_tree
    shape = next(i for i in items if i.item_type == 'PANEL' and i.name == 'Shape')
    lip = _iface_input(ng, "Lip Height", 'NodeSocketFloat', 0.25 * tile, 0.05 * tile, big,
                       "Track: how far its rims rise to the edges, from the floor a Segment Length in", parent=shape)
    height = next(i for i in items if i.item_type == 'SOCKET' and i.name == 'Height')
    ng.interface.move_to_parent(lip, shape, height.position + 1)
    panel = _iface_panel(ng, "Bank Into Bends", "Lean the path into its bends, the outside edge raised, as a racetrack "
                         "does: easing in and out along the path, level on the straights", True)
    toggle = _iface_input(ng, "Bank Into Bends", 'NodeSocketBool', False, parent=panel,
                          desc="Lean the path into its bends (a Track does): the outside edge rises")
    toggle.is_panel_toggle = True
    for name, default, top, desc in (
            ("Banking", 20.0, 60.0, "How far the path leans on a bend whose radius is the path's Width; a gentler bend "
                                    "leans less, in proportion"),
            ("Max Bank", 30.0, 45.0, "The path never leans further than this")):
        s = ng.interface.new_socket(name, in_out='INPUT', socket_type='NodeSocketFloat', parent=panel)
        s.subtype = 'ANGLE'
        s.default_value, s.min_value, s.max_value = math.radians(default), 0.0, math.radians(top)
        s.description = desc
    _iface_input(ng, "Bank Ease", 'NodeSocketFloat', 3.0 * tile, 0.05 * tile, big,
                 "How far along the path the lean builds up into a bend and comes out of it", parent=panel)
    rows = next(i for i in items if i.item_type == 'PANEL' and i.name == 'Rows')
    ng.interface.move(panel, rows.position)                 # after Shape, before Rows
    I = gi.outputs
    b.feed(track_row.inputs['Geometry'], _track_profile(b, I, floor_points))

    # each ring's lean (LEAN) on the swept curve: the sweep, the corners' mitres and the rows held onto them are built
    # level, exactly as without it (its folds and holds stay a level path's)
    uses = [link.to_socket for link in ng.links if link.from_socket == path_geo]
    leaning = _bank_into_bends(b, I, path_geo, row)
    for socket in uses:
        b.feed(socket, leaning)
    # then every point turns about its ring's centre line by the ring's lean, a point held onto a corner by the
    # corner's: its place in the cross-section (X sideways, Y up) on the ring's frame turned by the lean. A corner's
    # cross-section is widened level only (along its level normal), so its raised edge stands as high as its
    # neighbours' rather than up to MITRE_LIMIT times higher
    parts = b.corner_parts
    cap, C, S, corners, done = parts['capture'], parts['C'], parts['S'], parts['corners'], parts['done']
    for name, kind, field in (('Lean', 'FLOAT', _attr(b, LEAN, 'FLOAT', (0, 4600))), ('Widen', 'FLOAT', parts['widen'])):
        cap.capture_items.new(kind, name)
        b.feed(_named_socket(cap.inputs, name, cap), field)
        C[name] = _named_socket(cap.outputs, name, cap)
    frame = b.node('FunctionNodeFloatToInt', (3200, 4400), rounding_mode='ROUND')
    b.feed(frame.inputs['Float'], _attr(b, FRAME, 'FLOAT', (3000, 4400)))

    def at(value, kind, yy):
        n = b.node('GeometryNodeSampleIndex', (3400, yy), data_type=kind, domain='POINT')
        b.feed(n.inputs['Geometry'], corners)
        b.feed(n.inputs['Value'], value)
        b.feed(n.inputs['Index'], frame.outputs['Integer'])
        return n.outputs['Value']
    point, sideways, upright = (at(C[name], 'FLOAT_VECTOR', 4400 + 150 * k)
                                for k, name in enumerate(('Point', 'Sideways', 'Upright')))
    radius, sharp, widen, lean = (at(C[name], 'FLOAT', 4850 + 150 * k)
                                  for k, name in enumerate(('Radius', 'Sharp', 'Widen', 'Lean')))
    turn = b.math('MULTIPLY', lean, BANK_SIDE, (3600, 5300))
    cos, sin = b.math('COSINE', turn, 0.0, (3750, 5300)), b.math('SINE', turn, 0.0, (3750, 5450))
    turned_side = b.vmath('ADD', _scaled(b, sideways, cos), _scaled(b, upright, sin), (3900, 4400))
    turned_up = b.vmath('SUBTRACT', _scaled(b, upright, cos), _scaled(b, sideways, sin), (3900, 4550))
    more = b.math('MULTIPLY', sharp, b.math('SUBTRACT', widen, 1.0), (3900, 4850))

    def widened(axis, yy):
        return b.vmath('ADD', axis, _scaled(b, sideways, b.math('MULTIPLY', _dot(b, axis, sideways), more)), (4100, yy))
    place = b.vmath('ADD', _scaled(b, widened(turned_side, 4400), b.math('MULTIPLY', S['X'], radius)),
                    _scaled(b, widened(turned_up, 4550), b.math('MULTIPLY', S['Y'], radius)), (4300, 4400))
    leant = b.vmath('ADD', point, place, (4450, 4400))
    consumers = [link.to_socket for link in ng.links if link.from_socket == done]
    lean_points = b.node('GeometryNodeSetPosition', (4500, 4200), label="Lean into the bends")
    b.feed(lean_points.inputs['Geometry'], done)
    b.feed(lean_points.inputs['Position'], leant)
    pick = b.node('GeometryNodeSwitch', (4700, 4200), input_type='GEOMETRY')
    b.feed(pick.inputs['Switch'], I['Bank Into Bends'])
    b.feed(pick.inputs['False'], done)
    b.feed(pick.inputs['True'], lean_points.outputs['Geometry'])
    finished = _forget(b, pick.outputs['Output'], (FRAME, LEAN), (4900, 4200))
    for socket in consumers:
        b.feed(socket, finished)


def _track_profile(b, I, floor_points, x=-1100, y=-2300):
    """(version 12) The Track's cross-section, left to right: a skirt from Height below the floor up to the lip, a rim
    sloping down from the lip (Lip Height above the floor) to the floor over one Segment Length (at most a quarter of
    the Width), the floor, the rim and the skirt on the right. Its edges are half the Width out, as a ledge's walls are,
    and the rim is a whole row wide as the floor's strips are: a kerb narrower than a row folded through itself where
    a corner's mitre held its two edges onto a corner turned well away from them. Profile -Y is up."""
    lip = I['Lip Height']
    edge = b.math('MULTIPLY', I['Width'], 0.5, (x, y))
    nedge = b.math('MULTIPLY', I['Width'], -0.5, (x, y - 80))
    rim = b.math('MINIMUM', I['Segment Length'], b.math('MULTIPLY', I['Width'], 0.25), (x + 150, y - 240))
    inner = b.math('SUBTRACT', edge, rim, (x + 150, y))
    ninner = b.math('MULTIPLY', inner, -1.0, (x + 150, y - 80))
    up = b.math('MULTIPLY', lip, -1.0, (x + 150, y - 160))
    h = I['Height']
    # the skirt in courses about one Segment Length tall, as a ledge's walls
    courses = b.math('ADD', b.math('MAXIMUM', b.math('CEIL', b.math('SUBTRACT', b.math(
        'DIVIDE', b.math('ADD', h, lip), b.math('MAXIMUM', I['Segment Length'], 0.0001)), COURSE_SLACK)),
                                   1.0), 1.0, (x + 300, y - 240))
    pick = b.node('GeometryNodeSwitch', (x + 450, y - 240), input_type='INT')
    b.feed(pick.inputs['Switch'], I['Wall Courses'])
    b.feed(pick.inputs['False'], 2)
    b.feed(pick.inputs['True'], courses)

    def piece(a, c, count, k):
        yy = y - 100 * k
        return b.resample_count(b.line(b.xyz(*a, 0.0, (x + 600, yy)), b.xyz(*c, 0.0, (x + 600, yy - 40)),
                                       (x + 750, yy)), count, (x + 900, yy))
    floor = piece((ninner, 0.0), (inner, 0.0), floor_points(b.math('MULTIPLY', inner, 2.0, (x + 450, y - 400))), 2)
    return b.join([piece((nedge, h), (nedge, up), pick.outputs['Output'], 0), piece((nedge, up), (ninner, 0.0), 2, 1),
                   floor, piece((inner, 0.0), (edge, up), 2, 3), piece((edge, up), (edge, h), pick.outputs['Output'], 4)],
                  (x + 1100, y))


LEDGE_PLACE = '_ps1_path_ledge_place'    # (version 14) inside the group: a ledge point's place in its cross-section
WALL_AT, WALL_KEY, WALL_RING, WALL_OUT, WALL_END, WALL_CELL = (
    '_ps1_path_wall_at', '_ps1_path_wall_key', '_ps1_path_wall_ring', '_ps1_path_wall_out', '_ps1_path_wall_end',
    '_ps1_path_wall_cell')     # (version 14) inside the group, while the end walls are made


def _ledge_end_walls(b, I, mesh, across, down, profile, x=700, y=-2600):
    """(version 14) Fill Caps on a Ledge: each open end of the path closed by a wall of quads down to the ledge's foot,
    a column under each strip of its top and a row for each course of its walls, so every edge of it meets one of the
    ledge's own (no T-junction). The wall's edge points are the end ring's own points, looked up by their place in the
    cross-section (LEDGE_PLACE), so Merge by Distance welds them exactly wherever the ring was moved (a corner's hold,
    a lean, the curve's radius); a point inside lies on its row, as far across as its column. Its faces face out of
    the path. Returns the walls: none unless Fill Caps is on, the profile is a Ledge and it has a Height.
    `across`: the points across the top; `down`: the points down each wall."""
    C, corners = b.corner_parts['C'], b.corner_parts['corners']
    m = b.math
    # an open spline's first and last ring, keyed by its first ring's index, twice, and 1 at the last ring
    at_last = m('GREATER_THAN', C['Place'], 0.5, (x, y))
    is_end = m('MULTIPLY', m('MULTIPLY', m('SUBTRACT', 1.0, C['Cyclic'], (x, y - 50)),
                             m('GREATER_THAN', C['Points'], 1.5, (x, y - 100))),
               m('MAXIMUM', m('LESS_THAN', C['Place'], 0.5, (x, y - 150)),
                 m('GREATER_THAN', C['Place'], m('SUBTRACT', C['Points'], 1.5, (x, y - 200)), (x + 150, y - 200)),
                 (x + 150, y - 150)), (x + 300, y - 100))
    ring = m('ADD', m('MULTIPLY', m('SUBTRACT', C['Index'], C['Place'], (x, y - 250)), 2.0, (x + 150, y - 250)), at_last,
             (x + 300, y - 250))

    # the end rings' points, each at its key (its index along its part, its part, its end): found by Sample Nearest
    place = b.node('ShaderNodeSeparateXYZ', (x + 150, y - 400))
    b.feed(place.inputs['Vector'], _attr(b, LEDGE_PLACE, 'FLOAT_VECTOR', (x, y - 400)))
    keyed = _store(b, _store(b, mesh, WALL_AT, 'FLOAT_VECTOR', b.node('GeometryNodeInputPosition', (x + 300, y - 550))
                             .outputs['Position'], (x + 450, y - 300)),
                   WALL_KEY, 'FLOAT_VECTOR', b.xyz(place.outputs['X'], place.outputs['Y'], ring, (x + 450, y - 450)),
                   (x + 600, y - 300))
    found = b.node('GeometryNodeMeshToPoints', (x + 750, y - 300))
    _set_menu_or_prop(found, 'Mode', 'Vertices', 'mode', 'VERTICES')
    b.feed(found.inputs['Mesh'], keyed)
    b.feed(found.inputs['Selection'], m('MULTIPLY', is_end, m('GREATER_THAN', place.outputs['Y'], 0.5), (x + 600, y - 500)))
    anchors = b.node('GeometryNodeSetPosition', (x + 900, y - 300), label="End rings' points at their keys")
    b.feed(anchors.inputs['Geometry'], found.outputs['Points'])
    b.feed(anchors.inputs['Position'], _attr(b, WALL_KEY, 'FLOAT_VECTOR', (x + 750, y - 450)))
    anchors = anchors.outputs['Geometry']

    # a grid of across x down points on each open end, each point knowing its column and row (row 0 the top)
    tangent = b.node('GeometryNodeInputTangent', (x, y - 700)).outputs['Tangent']
    outward = _scaled(b, tangent, m('SUBTRACT', m('MULTIPLY', at_last, 2.0, (x, y - 800)), 1.0, (x + 150, y - 800)),
                      (x + 300, y - 700))
    tagged = _store(b, _store(b, _store(b, corners, WALL_RING, 'FLOAT', ring, (x + 450, y - 650)),
                              WALL_OUT, 'FLOAT_VECTOR', outward, (x + 600, y - 650)),
                    WALL_END, 'FLOAT', is_end, (x + 750, y - 650))
    ends = b.node('GeometryNodeCurveToPoints', (x + 900, y - 650))
    _set_menu_or_prop(ends, 'Mode', 'Evaluated', 'mode', 'EVALUATED')
    b.feed(ends.inputs['Curve'], tagged)
    only = b.node('GeometryNodeDeleteGeometry', (x + 1050, y - 650), label="Open ends", domain='POINT')
    b.feed(only.inputs['Geometry'], ends.outputs['Points'])
    b.feed(only.inputs['Selection'], m('LESS_THAN', _attr(b, WALL_END, 'FLOAT', (x + 900, y - 800)), 0.5))
    grid = b.node('GeometryNodeMeshGrid', (x + 900, y - 950))
    b.feed(grid.inputs['Size X'], 1.0)
    b.feed(grid.inputs['Size Y'], 1.0)
    b.feed(grid.inputs['Vertices X'], across)
    b.feed(grid.inputs['Vertices Y'], down)
    idx = b.node('GeometryNodeInputIndex', (x + 900, y - 1100)).outputs['Index']
    cell = b.xyz(m('FLOOR', m('DIVIDE', idx, down, (x + 1050, y - 1100)), 0.0, (x + 1200, y - 1100)),
                 m('MODULO', idx, down, (x + 1050, y - 1200)), 0.0, (x + 1350, y - 1100))
    inst = b.node('GeometryNodeInstanceOnPoints', (x + 1200, y - 650))
    b.feed(inst.inputs['Points'], only.outputs['Geometry'])
    b.feed(inst.inputs['Instance'], _store(b, grid.outputs['Mesh'], WALL_CELL, 'FLOAT_VECTOR', cell, (x + 1050, y - 950)))
    real = b.node('GeometryNodeRealizeInstances', (x + 1350, y - 650))
    b.feed(real.inputs['Geometry'], inst.outputs['Instances'])

    # each grid point onto its end ring: the top row onto the top's points, the first and last columns onto the walls'
    # points, the rest along its row between them
    cs = b.node('ShaderNodeSeparateXYZ', (x + 1350, y - 950))
    b.feed(cs.inputs['Vector'], _attr(b, WALL_CELL, 'FLOAT_VECTOR', (x + 1200, y - 950)))
    col, row = cs.outputs['X'], cs.outputs['Y']
    own = _attr(b, WALL_RING, 'FLOAT', (x + 1350, y - 1250))
    last_row = m('SUBTRACT', down, 1.0, (x + 1500, y - 1250))
    last_col = m('SUBTRACT', across, 1.0, (x + 1500, y - 1350))

    def point(index, part, yy):
        near = b.node('GeometryNodeSampleNearest', (x + 1800, yy), domain='POINT')
        b.feed(near.inputs['Geometry'], anchors)
        b.feed(near.inputs['Sample Position'], b.xyz(index, part, own, (x + 1650, yy)))
        at = b.node('GeometryNodeSampleIndex', (x + 1950, yy), data_type='FLOAT_VECTOR', domain='POINT')
        b.feed(at.inputs['Geometry'], anchors)
        b.feed(at.inputs['Value'], _attr(b, WALL_AT, 'FLOAT_VECTOR', (x + 1800, yy - 150)))
        b.feed(at.inputs['Index'], near.outputs['Index'])
        return at.outputs['Value']
    top = point(col, 2.0, y - 900)
    left = point(m('SUBTRACT', last_row, row, (x + 1500, y - 1100)), 1.0, y - 1100)
    right = point(row, 3.0, y - 1300)
    share = m('DIVIDE', col, m('MAXIMUM', last_col, 1.0, (x + 1650, y - 1500)), (x + 1800, y - 1500))
    spot = b.vmath('ADD', left, _scaled(b, b.vmath('SUBTRACT', right, left, (x + 2100, y - 1400)), share,
                                        (x + 2250, y - 1400)), (x + 2400, y - 1300))

    def exact(when, value, otherwise, yy):
        n = b.node('GeometryNodeSwitch', (x + 2550, yy), input_type='VECTOR')
        b.feed(n.inputs['Switch'], when)
        b.feed(n.inputs['False'], otherwise)
        b.feed(n.inputs['True'], value)
        return n.outputs['Output']
    spot = exact(m('GREATER_THAN', col, m('SUBTRACT', last_col, 0.5), (x + 2400, y - 1500)), right, spot, y - 1300)
    spot = exact(m('LESS_THAN', row, 0.5, (x + 2400, y - 900)), top, spot, y - 1100)
    placed = b.node('GeometryNodeSetPosition', (x + 2700, y - 650), label="Each end wall's points onto its end ring")
    b.feed(placed.inputs['Geometry'], real.outputs['Geometry'])
    b.feed(placed.inputs['Position'], spot)
    # facing out of the path
    normal = b.node('GeometryNodeInputNormal', (x + 2700, y - 850)).outputs['Normal']
    flip = b.node('GeometryNodeFlipFaces', (x + 2900, y - 650))
    b.feed(flip.inputs['Mesh'], placed.outputs['Geometry'])
    b.feed(flip.inputs['Selection'], m('LESS_THAN', _dot(b, normal, _attr(b, WALL_OUT, 'FLOAT_VECTOR', (x + 2700, y - 1000)),
                                                       (x + 2850, y - 850)), 0.0, (x + 2900, y - 850)))
    # UVs as on the ledge's walls: up the wall and along it (here across), in UV Tile Size repeats
    tex = b.xyz(m('DIVIDE', m('MULTIPLY', m('DIVIDE', m('SUBTRACT', last_row, row), m('MAXIMUM', last_row, 1.0)),
                                  I['Height']), I['UV Tile Size']),
                m('DIVIDE', m('MULTIPLY', share, I['Width']), I['UV Tile Size']), 0.0, (x + 3000, y - 1000))
    uv = b.node('GeometryNodeStoreNamedAttribute', (x + 3100, y - 650), label="UVMap", data_type='FLOAT2',
                domain='CORNER')
    uv.inputs['Name'].default_value = "UVMap"
    b.feed(uv.inputs['Geometry'], flip.outputs['Mesh'])
    b.feed(uv.inputs['Value'], tex)
    walls = _forget(b, uv.outputs['Geometry'], (WALL_RING, WALL_OUT, WALL_END, WALL_CELL), (x + 3300, y - 650))
    # only for Fill Caps on a Ledge (its cross-section carries LEDGE_PLACE) with a Height
    sides = b.node('ShaderNodeSeparateXYZ', (x + 2700, y - 1700))
    b.feed(sides.inputs['Vector'], _attr(b, LEDGE_PLACE, 'FLOAT_VECTOR', (x + 2550, y - 1700)))
    ledge = b.node('GeometryNodeAttributeStatistic', (x + 2850, y - 1700), data_type='FLOAT', domain='POINT')
    b.feed(ledge.inputs['Geometry'], profile)
    b.feed(_named_socket(ledge.inputs, 'Attribute', ledge), sides.outputs['Y'])
    wanted = m('MULTIPLY', m('MULTIPLY', I['Fill Caps'], m('GREATER_THAN', _named_socket(ledge.outputs, 'Max', ledge),
                                                            0.5, (x + 3000, y - 1700)), (x + 3150, y - 1700)),
               m('GREATER_THAN', I['Height'], I['Merge Distance'], (x + 3000, y - 1850)), (x + 3300, y - 1700))
    pick = b.node('GeometryNodeSwitch', (x + 3500, y - 650), input_type='GEOMETRY')
    b.feed(pick.inputs['Switch'], wanted)
    b.feed(pick.inputs['True'], walls)
    return pick.outputs['Output']


BANK_TURN, BANK_SUM, BANK_HOLD = '_ps1_path_turn', '_ps1_path_turn_near', '_ps1_path_lean_hold'
LEAN = '_ps1_path_lean'     # on the swept curve's points and the mesh, inside the group: each ring's lean (version 12)
FRAME = '_ps1_path_frame'   # on the mesh, inside the group: the ring whose frame a point is on (a held one: its corner)
BANK_REACH = 64          # the rings each side of a ring whose turns its lean takes in, at most


def _bank_into_bends(b, I, curve, row, x=-100, y=4200):
    """(version 12) The swept curve with each ring's lean on its points (LEAN) with Bank Into Bends on, else the curve
    as it is.

    Each ring's lean follows how sharply the path turns near it, seen from above: the turn at every ring within Bank
    Ease of it along the path, weighed down to nothing at Bank Ease away, over Bank Ease (the mean curvature there, so
    a sharp corner's turn is spread over the rows either side and the lean eases in and out; a corner's weighs in fully
    as far as its mitre reaches, and a row on). Times the Width (and the point's radius) that is how tight the bend is
    next to the path's width; times Banking it is the lean, at most Max Bank, the outside of the bend raised.
    _track_and_banking turns each point about its ring's centre line by it, once the level path is built."""
    pos = b.node('GeometryNodeInputPosition', (x, y)).outputs['Position']
    before, has_before = _offset_point(b, -1, pos, 'FLOAT_VECTOR', (x, y + 150))
    after, has_after = _offset_point(b, 1, pos, 'FLOAT_VECTOR', (x, y + 300))
    span_in, len_in = _level(b, b.vmath('SUBTRACT', pos, before), (x + 400, y + 150))
    span_out, len_out = _level(b, b.vmath('SUBTRACT', after, pos), (x + 400, y + 300))
    turns = b.math('MULTIPLY', b.math('MULTIPLY', has_before, has_after),
                   b.math('MULTIPLY', b.math('GREATER_THAN', len_in, 1e-6), b.math('GREATER_THAN', len_out, 1e-6)))
    turn = b.math('MULTIPLY', b.math('ARCTAN2', _cross_z(b, span_in, span_out, (x + 800, y + 150)),
                                     _dot(b, span_in, span_out, (x + 800, y + 300))), turns)
    ease = b.math('MAXIMUM', I['Bank Ease'], 1e-4, (x, y - 200))
    # a sharp corner's lean holds level along the path as far as its mitre reaches, and a row on: the rows inside the
    # corner are held onto it (_mitre_sharp_corners), and a lean changing over them twisted the faces from the corner
    # to the first row left free until they folded
    radius = b.node('GeometryNodeInputRadius', (x, y - 350)).outputs['Radius']
    mitre = b.math('MINIMUM', b.math('TANGENT', b.math('MULTIPLY', b.math('ABSOLUTE', turn), 0.5)),
                   math.sqrt(MITRE_LIMIT ** 2 - 1.0), (x + 150, y - 350))
    plateau = b.math('MULTIPLY', _attr(b, CORNER_RING, 'FLOAT', (x + 150, y - 500)), b.math(
        'ADD', b.math('MULTIPLY', b.math('MULTIPLY', I['Width'], 0.5), b.math('MULTIPLY', radius, mitre)), row),
        (x + 300, y - 350))
    marked = _store(b, curve, BANK_TURN, 'FLOAT', turn, (x + 1100, y))
    marked = _store(b, marked, BANK_HOLD, 'FLOAT', plateau, (x + 1175, y))
    marked = _store(b, marked, BANK_SUM, 'FLOAT', _attr(b, BANK_TURN, 'FLOAT', (x + 1100, y + 200)), (x + 1250, y))
    widest = b.node('GeometryNodeAttributeStatistic', (x + 1100, y - 350), data_type='FLOAT', domain='POINT')
    b.feed(widest.inputs['Geometry'], marked)
    b.feed(_named_socket(widest.inputs, 'Attribute', widest), _attr(b, BANK_HOLD, 'FLOAT', (x + 950, y - 500)))
    # rings are at least about half a row apart (a corner's crowding ones are left out), so this many each side reach
    # Bank Ease past the longest hold
    reach = b.math('MINIMUM', b.math('ADD', b.math('CEIL', b.math('DIVIDE', b.math(
        'ADD', ease, _named_socket(widest.outputs, 'Max', widest)), b.math('MAXIMUM', b.math('MULTIPLY', row, 0.5),
                                                                          1e-4))), 2.0), BANK_REACH, (x + 1250, y - 200))
    zone_in = b.node('GeometryNodeRepeatInput', (x + 1400, y))
    zone_out = b.node('GeometryNodeRepeatOutput', (x + 2600, y))
    zone_in.pair_with_output(zone_out)
    b.feed(zone_in.inputs['Iterations'], reach)
    b.feed(zone_in.inputs['Geometry'], marked)
    step = b.math('ADD', zone_in.outputs['Iteration'], 1.0, (x + 1600, y - 200))
    arc = b.node('GeometryNodeSplineParameter', (x + 1400, y + 400)).outputs['Length']
    points = b.node('GeometryNodeSplineLength', (x + 1400, y + 550))
    cyclic = b.node('GeometryNodeInputSplineCyclic', (x + 1400, y + 700)).outputs['Cyclic']
    twice = b.math('MULTIPLY', step, 2.0, (x + 1600, y + 550))
    total = _attr(b, BANK_SUM, 'FLOAT', (x + 1600, y + 850))
    for k, way in enumerate((1.0, -1.0)):
        yy = y + 400 + 600 * k
        offset = b.math('MULTIPLY', step, way, (x + 1600, yy))
        their_turn, ok = _offset_point(b, offset, _attr(b, BANK_TURN, 'FLOAT', (x + 1600, yy + 100)), 'FLOAT',
                                       (x + 1750, yy))
        their_arc, _ok = _offset_point(b, offset, arc, 'FLOAT', (x + 1750, yy + 150))
        apart = b.math('MULTIPLY', b.math('SUBTRACT', their_arc, arc), way, (x + 2000, yy))
        apart = b.math('ADD', apart, b.math('MULTIPLY', b.math('LESS_THAN', apart, 0.0),
                                            points.outputs['Length']), (x + 2150, yy))     # round a closed loop
        # round a closed loop of few rings each ring counts once: the way back stops short of the way on
        once = b.math('LESS_THAN', twice, b.math('SUBTRACT', points.outputs['Point Count'], 0.5), (x + 2150, yy + 150))
        if way > 0:
            once = b.math('ADD', once, b.math('LESS_THAN', b.math('ABSOLUTE', b.math(
                'SUBTRACT', twice, points.outputs['Point Count'])), 0.5), (x + 2150, yy + 300))
        counts = b.math('MAXIMUM', b.math('SUBTRACT', 1.0, cyclic), once, (x + 2300, yy + 150))
        their_hold, _ok = _offset_point(b, offset, _attr(b, BANK_HOLD, 'FLOAT', (x + 1600, yy + 250)), 'FLOAT',
                                        (x + 1750, yy + 300))
        beyond = b.math('MAXIMUM', b.math('SUBTRACT', apart, their_hold), 0.0, (x + 2150, yy + 450))
        weight = b.math('MAXIMUM', b.math('SUBTRACT', 1.0, b.math('DIVIDE', beyond, ease)), 0.0, (x + 2300, yy))
        total = b.math('ADD', total, b.math('MULTIPLY', b.math('MULTIPLY', their_turn, weight),
                                            b.math('MULTIPLY', ok, counts)), (x + 2450, yy))
    b.feed(zone_out.inputs['Geometry'], _store(b, zone_in.outputs['Geometry'], BANK_SUM, 'FLOAT', total,
                                               (x + 2450, y)))
    summed = zone_out.outputs['Geometry']
    tight = b.math('MULTIPLY', b.math('DIVIDE', _attr(b, BANK_SUM, 'FLOAT', (x + 2600, y + 250)), ease),
                   b.math('MULTIPLY', I['Width'], radius), (x + 2800, y + 250))
    most = I['Max Bank']
    lean = b.math('MINIMUM', b.math('MAXIMUM', b.math('MULTIPLY', tight, I['Banking']),
                                    b.math('MULTIPLY', most, -1.0)), most, (x + 3000, y + 250))
    leant = _forget(b, _store(b, summed, LEAN, 'FLOAT', lean, (x + 3000, y)), (BANK_TURN, BANK_SUM, BANK_HOLD),
                    (x + 3200, y))
    pick = b.node('GeometryNodeSwitch', (x + 3600, y), input_type='GEOMETRY')
    b.feed(pick.inputs['Switch'], I['Bank Into Bends'])
    b.feed(pick.inputs['False'], curve)
    b.feed(pick.inputs['True'], leant)
    return pick.outputs['Output']


SHARP_TURN_COS = 0.866   # a path point where the path turns more than 30 degrees is a sharp corner
GUIDE_CORNER = '_ps1_path_guide_corner'   # inside the group: 1 on a guide point that is a sharp corner (version 11)
CORNER_ROW_SHARE = 0.25  # a gentler sharp guide point is a corner once its mitre reaches this share of a row
TIGHT_BEND = 0.9         # a smooth bend tighter than this times the cross-section's reach becomes a sharp corner
                         # (rows fold inside a bend under 1; a little under, a bend the rows step over stays smooth)
CORNER_GAP = 0.5         # an evenly spaced ring nearer a corner than this (in rows) is left out: the corner has its
                         # own (half a row: an isolated corner keeps the rows of version 8, which moved the nearest
                         # ring onto it)
CORNER_RING = '_ps1_path_corner_ring'   # on the path's points, inside the group: the ring stands on a sharp corner
MITRE_LIMIT = 4.0        # a corner's cross-section is widened at most this much (a turn of about 150 degrees)
MITRE_MARGIN = 0.05     # a ring point this near a corner's plane (in rows) joins the corner
MITRE_REACH = 24         # the rings each side of a corner that are held behind it, at most


def _dot(b, a, c, loc=(0, 0)):
    n = b.node('ShaderNodeVectorMath', loc, operation='DOT_PRODUCT')
    b.feed(n.inputs['Vector'], a)
    b.feed(_socket_by_identifier(n.inputs, 'Vector_001'), c)
    return n.outputs['Value']


def _scaled(b, v, f, loc=(0, 0)):
    n = b.node('ShaderNodeVectorMath', loc, operation='SCALE')
    b.feed(n.inputs['Vector'], v)
    b.feed(n.inputs['Scale'], f)
    return _socket_by_identifier(n.outputs, 'Vector')


def _turn_fields(b, x, y, cos_limit=SHARP_TURN_COS):
    """Fields on a curve's points: (position, the level unit span into the point, the one out of it, 1 where the path
    turns more than cos_limit allows there, seen from above: a sharp corner; an open spline's ends are none)."""
    pos = b.node('GeometryNodeInputPosition', (x, y)).outputs['Position']

    def neighbour(offset, yy):
        n = b.node('GeometryNodeOffsetPointInCurve', (x, yy))
        n.inputs['Offset'].default_value = offset
        at = b.node('GeometryNodeFieldAtIndex', (x + 200, yy), data_type='FLOAT_VECTOR', domain='POINT')
        b.feed(at.inputs['Index'], n.outputs['Point Index'])
        b.feed(at.inputs['Value'], pos)
        return at.outputs['Value'], n.outputs['Is Valid Offset']

    def level(span, yy):
        flat = b.vmath('MULTIPLY', span, (1.0, 1.0, 0.0), (x + 550, yy))
        size = b.node('ShaderNodeVectorMath', (x + 700, yy), operation='LENGTH')
        b.feed(size.inputs['Vector'], flat)
        return b.vmath('NORMALIZE', flat, None, (x + 850, yy)), b.math('GREATER_THAN', size.outputs['Value'], 1e-6)

    before, has_before = neighbour(-1, y + 200)
    after, has_after = neighbour(1, y + 400)
    span_in, runs_in = level(b.vmath('SUBTRACT', pos, before, (x + 400, y + 200)), y + 200)
    span_out, runs_out = level(b.vmath('SUBTRACT', after, pos, (x + 400, y + 400)), y + 400)
    sharp = b.math('MULTIPLY', b.math('MULTIPLY', b.math('MULTIPLY', has_before, has_after),
                                      b.math('MULTIPLY', runs_in, runs_out)),
                   b.math('LESS_THAN', _dot(b, span_in, span_out), cos_limit))
    return pos, span_in, span_out, sharp


def _attr(b, name, kind, loc=(0, 0)):
    n = b.node('GeometryNodeInputNamedAttribute', loc, data_type=kind)
    n.inputs['Name'].default_value = name
    return n.outputs['Attribute']


def _store(b, geometry, name, kind, value, loc=(0, 0), domain='POINT', selection=None):
    n = b.node('GeometryNodeStoreNamedAttribute', loc, data_type=kind, domain=domain)
    n.inputs['Name'].default_value = name
    b.feed(n.inputs['Geometry'], geometry)
    if selection is not None:
        b.feed(n.inputs['Selection'], selection)
    b.feed(n.inputs['Value'], value)
    return n.outputs['Geometry']


def _forget(b, geometry, names, loc=(0, 0)):
    for k, name in enumerate(names):
        n = b.node('GeometryNodeRemoveAttribute', (loc[0] + 150 * k, loc[1]))
        b.feed(n.inputs['Geometry'], geometry)
        n.inputs['Name'].default_value = name
        geometry = n.outputs['Geometry']
    return geometry


def _offset_point(b, offset, value, kind, loc=(0, 0)):
    """(the value at the point `offset` along this point's spline, 1 if there is one): cyclic splines wrap round."""
    n = b.node('GeometryNodeOffsetPointInCurve', loc)
    b.feed(n.inputs['Offset'], offset)
    at = b.node('GeometryNodeFieldAtIndex', (loc[0] + 200, loc[1]), data_type=kind, domain='POINT')
    b.feed(at.inputs['Index'], n.outputs['Point Index'])
    b.feed(at.inputs['Value'], value)
    return at.outputs['Value'], n.outputs['Is Valid Offset']


def _level(b, v, loc=(0, 0)):
    """(v seen from above, normalized; its length)"""
    flat = b.vmath('MULTIPLY', v, (1.0, 1.0, 0.0), loc)
    size = b.node('ShaderNodeVectorMath', (loc[0] + 150, loc[1]), operation='LENGTH')
    b.feed(size.inputs['Vector'], flat)
    return b.vmath('NORMALIZE', flat, None, (loc[0] + 300, loc[1])), size.outputs['Value']


def _cross_z(b, a, c, loc=(0, 0)):
    """The upright part of a x c: how far c turns left of a, seen from above."""
    n = b.node('ShaderNodeVectorMath', loc, operation='CROSS_PRODUCT')
    b.feed(n.inputs['Vector'], a)
    b.feed(_socket_by_identifier(n.inputs, 'Vector_001'), c)
    sep = b.node('ShaderNodeSeparateXYZ', (loc[0] + 150, loc[1]))
    b.feed(sep.inputs['Vector'], _socket_by_identifier(n.outputs, 'Vector'))
    return sep.outputs['Z']


def _guide_corner(b, x, y):
    """(version 11) 1 on a guide point whose handles turn the curve by GENTLE_CORNER or more, seen from above: the
    curve's own directions in (from its left handle) and out (to its right handle), or the spans to its neighbours
    where a handle has no length (a poly point). An open spline's ends are no corner."""
    pos = b.node('GeometryNodeInputPosition', (x, y)).outputs['Position']
    handles = b.node('GeometryNodeInputCurveHandlePositions', (x, y + 150))
    before, has_before = _offset_point(b, -1, pos, 'FLOAT_VECTOR', (x, y + 300))
    after, has_after = _offset_point(b, 1, pos, 'FLOAT_VECTOR', (x, y + 450))

    def direction(handle, chord, yy):
        unit, size = _level(b, handle, (x + 400, yy))
        fallback, _size = _level(b, chord, (x + 400, yy + 75))
        pick = b.node('GeometryNodeSwitch', (x + 900, yy), input_type='VECTOR')
        b.feed(pick.inputs['Switch'], b.math('GREATER_THAN', size, 1e-6))
        b.feed(pick.inputs['True'], unit)
        b.feed(pick.inputs['False'], fallback)
        return pick.outputs['Output']
    into = direction(b.vmath('SUBTRACT', pos, handles.outputs['Left']), b.vmath('SUBTRACT', pos, before), y)
    out = direction(b.vmath('SUBTRACT', handles.outputs['Right'], pos), b.vmath('SUBTRACT', after, pos), y + 200)
    return b.math('MULTIPLY', b.math('MULTIPLY', has_before, has_after),
                  b.math('LESS_THAN', _dot(b, into, out), math.cos(GENTLE_CORNER)))


def _straighten_tight_bends(b, poly, reach):
    """Version 9: a smooth bend tighter than the path's half width turns as one sharp corner. Returns the curve.

    Inside a bend whose radius is under the cross-section's reach the swept rows fold back over each other (a River
    Channel on a tight Z with automatic handles kept tees and crossing faces). Each run of the evaluated curve's points
    that bends that tightly is replaced by one point where the lines into and out of the run meet, so the bend is a
    sharp corner: a ring stands on it, mitred, and the rows inside the turn close onto it. A run whose two lines do
    not meet ahead of it (a hairpin turning 180 degrees) is left as it was. Gentler bends are not moved."""
    x, y = -1100, 2600
    pos = b.node('GeometryNodeInputPosition', (x, y)).outputs['Position']
    before, has_before = _offset_point(b, -1, pos, 'FLOAT_VECTOR', (x, y + 150))
    after, has_after = _offset_point(b, 1, pos, 'FLOAT_VECTOR', (x, y + 300))
    span_in, len_in = _level(b, b.vmath('SUBTRACT', pos, before), (x + 400, y + 150))
    span_out, len_out = _level(b, b.vmath('SUBTRACT', after, pos), (x + 400, y + 300))
    angle = b.math('ARCCOSINE', b.math('MINIMUM', b.math('MAXIMUM', _dot(b, span_in, span_out), -1.0), 1.0))
    bend = b.math('DIVIDE', b.math('MULTIPLY', b.math('ADD', len_in, len_out), 0.5), b.math('MAXIMUM', angle, 1e-6))
    radius = b.node('GeometryNodeInputRadius', (x, y + 450)).outputs['Radius']
    tight = b.math('MULTIPLY', b.math('MULTIPLY', b.math('MULTIPLY', has_before, has_after),
                                      b.math('MULTIPLY', b.math('GREATER_THAN', len_in, 1e-6),
                                             b.math('GREATER_THAN', len_out, 1e-6))),
                   b.math('MULTIPLY', b.math('GREATER_THAN', angle, 0.01),
                          b.math('LESS_THAN', bend, b.math('MULTIPLY', b.math('MULTIPLY', reach, radius), TIGHT_BEND))))
    TIGHT = '_ps1_path_tight'
    marked = _store(b, poly, TIGHT, 'FLOAT', tight, (x + 800, y))
    t = _attr(b, TIGHT, 'FLOAT', (x + 800, y + 600))
    t_before, _ok = _offset_point(b, -1, t, 'FLOAT', (x + 800, y + 750))
    first = b.math('MULTIPLY', t, b.math('LESS_THAN', b.math('MULTIPLY', t_before, has_before), 0.5))
    runs = b.node('GeometryNodeAccumulateField', (x + 1100, y + 750), data_type='FLOAT', domain='POINT')
    b.feed(runs.inputs['Value'], first)
    group = b.math('SUBTRACT', b.math('MULTIPLY', b.math('ADD', runs.outputs['Leading'], 1.0), t), 1.0)   # -1: none
    count = b.node('GeometryNodeAccumulateField', (x + 1300, y + 750), data_type='FLOAT', domain='POINT')
    count.inputs['Value'].default_value = 1.0
    group_id = b.node('FunctionNodeFloatToInt', (x + 1300, y + 900), rounding_mode='ROUND')
    b.feed(group_id.inputs['Float'], group)
    b.feed(count.inputs['Group ID'], group_id.outputs['Integer'])
    place, size = count.outputs['Leading'], count.outputs['Total']        # 1 for the run's first point
    p_start, _ok = _offset_point(b, b.math('SUBTRACT', 1.0, place), pos, 'FLOAT_VECTOR', (x + 1500, y + 600))
    p_before, ok_before = _offset_point(b, b.math('MULTIPLY', place, -1.0), pos, 'FLOAT_VECTOR', (x + 1500, y + 750))
    p_end, _ok = _offset_point(b, b.math('SUBTRACT', size, place), pos, 'FLOAT_VECTOR', (x + 1500, y + 900))
    p_after, ok_after = _offset_point(b, b.math('ADD', b.math('SUBTRACT', size, place), 1.0), pos, 'FLOAT_VECTOR',
                                      (x + 1500, y + 1050))
    d_in, _l = _level(b, b.vmath('SUBTRACT', p_start, p_before), (x + 1900, y + 600))
    d_out, _l = _level(b, b.vmath('SUBTRACT', p_after, p_end), (x + 1900, y + 750))
    gap = b.vmath('MULTIPLY', b.vmath('SUBTRACT', p_after, p_before), (1.0, 1.0, 0.0), (x + 1900, y + 900))
    turn = _cross_z(b, d_in, d_out, (x + 2200, y + 600))
    ahead = b.math('DIVIDE', _cross_z(b, gap, d_out, (x + 2200, y + 750)), turn)
    back = b.math('DIVIDE', _cross_z(b, gap, d_in, (x + 2200, y + 900)), turn)
    meet = b.vmath('ADD', p_before, _scaled(b, d_in, ahead), (x + 2500, y + 600))
    sep = b.node('ShaderNodeSeparateXYZ', (x + 2650, y + 600))
    b.feed(sep.inputs['Vector'], meet)
    own = b.node('ShaderNodeSeparateXYZ', (x + 2650, y + 750))
    b.feed(own.inputs['Vector'], pos)
    corner = b.xyz(sep.outputs['X'], sep.outputs['Y'], own.outputs['Z'], (x + 2800, y + 600))
    valid = b.math('MULTIPLY', b.math('MULTIPLY', b.math('MULTIPLY', t, b.math('MULTIPLY', ok_before, ok_after)),
                                      b.math('GREATER_THAN', b.math('ABSOLUTE', turn), 0.25)),
                   b.math('MULTIPLY', b.math('GREATER_THAN', ahead, 0.0), b.math('LESS_THAN', back, 0.0)))
    middle = b.math('FLOOR', b.math('MULTIPLY', b.math('ADD', size, 1.0), 0.5))
    kept = b.math('LESS_THAN', b.math('ABSOLUTE', b.math('SUBTRACT', place, middle)), 0.5)
    KEEP, DROP = '_ps1_path_bend_corner', '_ps1_path_bend_gone'
    staged = _store(b, _store(b, marked, KEEP, 'BOOLEAN', b.math('MULTIPLY', valid, kept), (x + 2800, y)),
                    DROP, 'BOOLEAN', b.math('MULTIPLY', valid, b.math('SUBTRACT', 1.0, kept)), (x + 2950, y))
    move = b.node('GeometryNodeSetPosition', (x + 3100, y), label="Tight bends to sharp corners")
    b.feed(move.inputs['Geometry'], staged)
    b.feed(move.inputs['Selection'], _attr(b, KEEP, 'BOOLEAN', (x + 3100, y + 200)))
    b.feed(move.inputs['Position'], corner)
    gone = b.node('GeometryNodeDeleteGeometry', (x + 3300, y), label="The rest of each tight bend", domain='POINT')
    b.feed(gone.inputs['Geometry'], move.outputs['Geometry'])
    b.feed(gone.inputs['Selection'], _attr(b, DROP, 'BOOLEAN', (x + 3300, y + 200)))
    return _forget(b, gone.outputs['Geometry'], (TIGHT, KEEP, DROP), (x + 3500, y))


def _rings_on_sharp_corners(b, curve, resample, reach, row=None):
    """Versions 8 and 9: a ring on each sharp corner of the path. Returns the resampled curve socket to carry on from.

    Resample Curve spaces the rings evenly along the path, so a sharp corner (vector handles, a poly spline) fell
    between two rings and was cut off, unless the spans happened to be whole rows long. A ring now stands on every
    sharp corner, marked (CORNER_RING), so the path turns where the curve does and _mitre_sharp_corners has the whole
    turn at one ring. Version 8 moved the ring nearest each corner onto it, so of two corners closer than a row only
    one had a ring; version 9 puts a ring on each corner and leaves out the evenly spaced rings within CORNER_GAP of a
    row of one (never an open path's ends). A corner is a point of the curve as Blender evaluates it (Resolution U),
    after _straighten_tight_bends; a curve with no sharp corner keeps its rings exactly."""
    evaluated = b.node('GeometryNodeResampleCurve', (-1100, 1500), label="Evaluated curve")
    _set_menu_or_prop(evaluated, 'Mode', 'Evaluated', 'mode', 'EVALUATED')
    # (version 11) a guide point whose handles turn the curve (Vector handles, Free ones set so, any poly point) is a
    # corner however gently it turns: with fine rows and a wide path a 20-degree corner folded as a sharp one does.
    # Marked on the guide's points; the evaluated curve keeps 1 exactly where they are
    b.feed(evaluated.inputs['Curve'], _store(b, curve, GUIDE_CORNER, 'FLOAT', _guide_corner(b, -1500, 2900),
                                            (-1300, 1500)))
    poly = _straighten_tight_bends(b, evaluated.outputs['Curve'], reach)
    ARC, SPLINE, TOTAL, CYCLIC, TILT = ('_ps1_path_arc', '_ps1_path_spline', '_ps1_path_total', '_ps1_path_cyclic',
                                        '_ps1_path_tilt')
    spline = b.node('GeometryNodeFieldOnDomain', (-900, 1900), data_type='INT', domain='CURVE')
    b.feed(spline.inputs['Value'], b.node('GeometryNodeInputIndex', (-1100, 1900)).outputs['Index'])
    cyclic = b.node('GeometryNodeInputSplineCyclic', (-1100, 2050)).outputs['Cyclic']
    total = b.node('GeometryNodeSplineLength', (-1100, 2200)).outputs['Length']
    tilt = b.node('GeometryNodeInputCurveTilt', (-1100, 2350)).outputs['Tilt']
    keyed = poly
    for k, (name, kind, value) in enumerate(((SPLINE, 'FLOAT', spline.outputs['Value']), (CYCLIC, 'FLOAT', cyclic),
                                             (TOTAL, 'FLOAT', total), (TILT, 'FLOAT', tilt))):
        keyed = _store(b, keyed, name, kind, value, (-700 + 150 * k, 1500))
    _pos, _in, _out, sharp = _turn_fields(b, -1100, 1700)
    # a guide's sharp point gentler than that is a corner once its mitre would reach CORNER_ROW_SHARE of a row along
    # the path (the reach times the tangent of half the turn): the rows inside it fold past each other from there.
    # At the default Width and rows that is about the 30 degrees above; with fine rows on a wide path a few degrees
    _pos, span_in, span_out, _turns = _turn_fields(b, -1100, 3300, math.cos(GENTLE_CORNER))
    half = b.math('MULTIPLY', b.math('ARCCOSINE', b.math('MINIMUM', b.math('MAXIMUM', _dot(b, span_in, span_out),
                                                                           -1.0), 1.0)), 0.5)
    radius = b.node('GeometryNodeInputRadius', (-900, 3500)).outputs['Radius']
    if row is None:                     # the row length itself, not the hair shorter one Resample Curve is given
        row = resample.inputs['Length'].links[0].from_socket
    folds = b.math('GREATER_THAN', b.math('MULTIPLY', b.math('MULTIPLY', reach, radius), b.math('TANGENT', half)),
                   b.math('MULTIPLY', row, CORNER_ROW_SHARE))
    gentle = b.math('MULTIPLY', b.math('MULTIPLY', _turns, folds),
                    b.math('GREATER_THAN', _attr(b, GUIDE_CORNER, 'FLOAT', (-900, 3300)), 0.999))
    sharp = b.math('MAXIMUM', sharp, gentle)
    arc = b.node('GeometryNodeSplineParameter', (-700, 1900)).outputs['Length']
    corners_curve = _store(b, _store(b, keyed, ARC, 'FLOAT', arc, (-100, 1700)), CORNER_RING, 'BOOLEAN', True,
                           (50, 1700))
    only = b.node('GeometryNodeDeleteGeometry', (200, 1700), label="Sharp corners", domain='POINT')
    b.feed(only.inputs['Geometry'], corners_curve)
    b.feed(only.inputs['Selection'], b.math('LESS_THAN', sharp, 0.5))

    def points(geometry, loc):
        n = b.node('GeometryNodeCurveToPoints', loc)
        _set_menu_or_prop(n, 'Mode', 'Evaluated', 'mode', 'EVALUATED')
        b.feed(n.inputs['Curve'], geometry)
        return n.outputs['Points']
    corners = points(only.outputs['Geometry'], (400, 1700))

    # the evenly spaced rings, each with its distance along the evaluated curve (Resample Curve spaces them evenly:
    # place / rows of the length)
    ng = b.ng
    ng.links.remove(resample.inputs['Curve'].links[0])
    b.feed(resample.inputs['Curve'], keyed)
    place = b.node('GeometryNodeSplineParameter', (-100, 1300)).outputs['Index']
    count = b.node('GeometryNodeSplineLength', (-100, 1150)).outputs['Point Count']
    rows = b.math('MAXIMUM', b.math('SUBTRACT', b.math('ADD', count, _attr(b, CYCLIC, 'FLOAT', (-100, 1000))), 1.0),
                  1.0)
    row = b.math('DIVIDE', _attr(b, TOTAL, 'FLOAT', (-100, 850)), rows)
    ring_arc = b.math('MULTIPLY', place, row)
    open_end = b.math('MULTIPLY', b.math('LESS_THAN', _attr(b, CYCLIC, 'FLOAT', (100, 850)), 0.5),
                      b.math('MAXIMUM', b.math('LESS_THAN', place, 0.5),
                             b.math('GREATER_THAN', place, b.math('SUBTRACT', count, 1.5))))
    rings_curve = _store(b, _store(b, _store(b, resample.outputs['Curve'], ARC, 'FLOAT', ring_arc, (100, 1300)),
                                   '_ps1_path_row', 'FLOAT', row, (250, 1300)),
                         '_ps1_path_end', 'FLOAT', open_end, (400, 1300))
    rings = points(rings_curve, (550, 1300))

    # how far along the curve each ring is from the nearest corner on its own spline (round a closed one both ways)
    key = b.xyz(_attr(b, ARC, 'FLOAT', (600, 2000)), b.math('MULTIPLY', _attr(b, SPLINE, 'FLOAT', (600, 2150)), 1e4),
                0.0, (800, 2000))
    keyed_corners = b.node('GeometryNodeSetPosition', (800, 1700), label="Corners by distance along the path")
    b.feed(keyed_corners.inputs['Geometry'], corners)
    b.feed(keyed_corners.inputs['Position'], key)
    corner_count = b.node('GeometryNodeAttributeDomainSize', (1000, 2150), component='POINTCLOUD')
    b.feed(corner_count.inputs['Geometry'], corners)
    own_spline = _attr(b, SPLINE, 'FLOAT', (1000, 2300))
    own_arc = _attr(b, ARC, 'FLOAT', (1000, 2450))
    loop = b.math('MULTIPLY', _attr(b, CYCLIC, 'FLOAT', (1000, 2600)), _attr(b, TOTAL, 'FLOAT', (1000, 2750)))
    nearest = None
    for k, shift in enumerate((0.0, 1.0, -1.0)):
        where = b.xyz(b.math('ADD', own_arc, b.math('MULTIPLY', loop, shift)), b.math('MULTIPLY', own_spline, 1e4),
                      0.0, (1200, 2000 + 300 * k))
        n = b.node('GeometryNodeSampleNearest', (1400, 2000 + 300 * k), domain='POINT')
        b.feed(n.inputs['Geometry'], keyed_corners.outputs['Geometry'])
        b.feed(n.inputs['Sample Position'], where)

        def at(value, yy):
            s = b.node('GeometryNodeSampleIndex', (1600, yy), data_type='FLOAT', domain='POINT')
            b.feed(s.inputs['Geometry'], corners)
            b.feed(s.inputs['Value'], value)
            b.feed(s.inputs['Index'], n.outputs['Index'])
            return s.outputs['Value']
        same = b.math('LESS_THAN', b.math('ABSOLUTE', b.math('SUBTRACT', at(_attr(b, SPLINE, 'FLOAT'), 2000 + 300 * k),
                                                             own_spline)), 0.5)
        apart = b.math('ABSOLUTE', b.math('SUBTRACT', b.math('ADD', own_arc, b.math('MULTIPLY', loop, shift)),
                                          at(_attr(b, ARC, 'FLOAT'), 2150 + 300 * k)))
        far = b.math('ADD', apart, b.math('MULTIPLY', b.math('SUBTRACT', 1.0, same), 1e9))
        nearest = far if nearest is None else b.math('MINIMUM', nearest, far)
    crowded = b.math('MULTIPLY', b.math('MULTIPLY', b.math('GREATER_THAN', corner_count.outputs['Point Count'], 0.5),
                                        b.math('LESS_THAN', _attr(b, '_ps1_path_end', 'FLOAT', (1800, 2300)), 0.5)),
                     b.math('LESS_THAN', nearest, b.math('MULTIPLY', _attr(b, '_ps1_path_row', 'FLOAT', (1800, 2450)),
                                                         CORNER_GAP)))
    thin = b.node('GeometryNodeDeleteGeometry', (1900, 1300), label="Rings crowding a corner", domain='POINT')
    b.feed(thin.inputs['Geometry'], _store(b, rings, CORNER_RING, 'BOOLEAN', False, (1700, 1300)))
    b.feed(thin.inputs['Selection'], crowded)

    # the rings and the corners in order along each spline, one spline again
    both = b.join([thin.outputs['Geometry'], corners], (2100, 1300))
    rebuilt = b.node('GeometryNodePointsToCurves', (2300, 1300), label="Rings and corners in order")
    b.feed(rebuilt.inputs['Points'], both)
    spline_id = b.node('FunctionNodeFloatToInt', (2100, 1500), rounding_mode='ROUND')
    b.feed(spline_id.inputs['Float'], _attr(b, SPLINE, 'FLOAT', (1900, 1500)))
    b.feed(rebuilt.inputs['Curve Group ID'], spline_id.outputs['Integer'])
    b.feed(rebuilt.inputs['Weight'], _attr(b, ARC, 'FLOAT', (1900, 1650)))
    closed = b.node('GeometryNodeFieldOnDomain', (2300, 1650), data_type='FLOAT', domain='CURVE')
    b.feed(closed.inputs['Value'], _attr(b, CYCLIC, 'FLOAT', (2100, 1650)))
    loops = b.node('GeometryNodeSetSplineCyclic', (2500, 1300))
    b.feed(loops.inputs['Curve'], rebuilt.outputs['Curves'])
    b.feed(loops.inputs['Cyclic'], b.math('GREATER_THAN', closed.outputs['Value'], 0.5))
    tilted = b.node('GeometryNodeSetCurveTilt', (2700, 1300))
    b.feed(tilted.inputs['Curve'], loops.outputs['Curve'])
    b.feed(tilted.inputs['Tilt'], _attr(b, TILT, 'FLOAT', (2500, 1500)))
    normal = b.node('GeometryNodeSetCurveNormal', (2900, 1300))
    _set_menu_or_prop(normal, 'Mode', 'Z Up', 'mode', 'Z_UP')
    b.feed(normal.inputs['Curve'], tilted.outputs['Curve'])
    return _forget(b, normal.outputs['Curve'], (ARC, SPLINE, TOTAL, CYCLIC, TILT, '_ps1_path_row', '_ps1_path_end',
                                                GUIDE_CORNER), (3100, 1300))


def _mitre_sharp_corners(b, path_geo, c2m, spacing):
    """Version 8: mitre the swept mesh at the path's sharp corners. Returns the mesh socket to carry on from.

    Curve to Mesh stands the corner's cross-section across the turn at its own width and the rings beside it square
    to their spans, so inside the turn the rings pass the corner: where a ring each side landed on the same point
    (an L of whole tiles, path as wide as two rows) they were merged and the corner's ring stood between them as a fin,
    its edges shared by three or four faces (a ledge's wall, a trough's bed). Here the corner's cross-section is
    widened onto the line where the two spans meet, seen from above, and every ring point that has passed a corner's
    plane goes onto the corner's point of the same place in the cross-section, so the inside of the turn closes on
    that line and Merge by Distance welds it. A path with no sharp corner is not moved at all."""
    ng = b.ng

    def dot(a, c, loc=(0, 0)):
        return _dot(b, a, c, loc)

    def scale(v, f, loc=(0, 0)):
        return _scaled(b, v, f, loc)

    def add(*vectors):
        total = vectors[0]
        for v in vectors[1:]:
            total = b.vmath('ADD', total, v)
        return total

    # --- each path point: its ring's frame, and its corner plane if the path turns sharply there
    pos, span_in, span_out, turns = _turn_fields(b, -100, 2900, math.cos(GENTLE_CORNER))
    marked = b.node('GeometryNodeInputNamedAttribute', (-100, 3500), data_type='BOOLEAN')
    marked.inputs['Name'].default_value = CORNER_RING
    sharp = b.math('MULTIPLY', turns, marked.outputs['Attribute'])       # a ring _rings_on_sharp_corners put there
    across = b.vmath('NORMALIZE', b.vmath('ADD', span_in, span_out, (600, 1800)), None, (750, 1800))
    widen = b.math('DIVIDE', 1.0, b.math('MAXIMUM', dot(across, span_in), 1.0 / MITRE_LIMIT))
    lean = b.math('MULTIPLY', b.math('SQRT', b.math('MAXIMUM', b.math('SUBTRACT', b.math('MULTIPLY', widen, widen),
                                                                      1.0), 0.0)), sharp)
    # the cross-section's X lies along the curve's normal (Z Up: level, square to the path), its Y along the third
    # axis, both times the point's radius
    sideways = b.node('GeometryNodeInputNormal', (300, 2250)).outputs['Normal']
    upright = b.vmath('CROSS_PRODUCT', b.node('GeometryNodeInputTangent', (300, 2100)).outputs['Tangent'], sideways,
                      (500, 2100))
    radius = b.math('MAXIMUM', b.node('GeometryNodeInputRadius', (300, 2400)).outputs['Radius'], 1e-6)
    place = b.node('GeometryNodeSplineParameter', (300, 2550)).outputs['Index']
    points = b.node('GeometryNodeSplineLength', (300, 2700)).outputs['Point Count']
    cyclic = b.node('GeometryNodeInputSplineCyclic', (300, 2850)).outputs['Cyclic']
    index = b.node('GeometryNodeInputIndex', (300, 3000)).outputs['Index']
    fields = [('Point', 'VECTOR', pos), ('Across', 'VECTOR', scale(across, sharp)),
              ('Sideways', 'VECTOR', sideways), ('Upright', 'VECTOR', upright),
              ('Corner Sideways', 'VECTOR', scale(sideways, b.math('MULTIPLY', widen, radius))),
              ('Corner Upright', 'VECTOR', scale(upright, radius)),
              ('Radius', 'FLOAT', radius), ('Sharp', 'FLOAT', sharp), ('Place', 'INT', place),
              ('Points', 'INT', points), ('Cyclic', 'BOOLEAN', cyclic), ('Index', 'INT', index)]
    cap = b.node('GeometryNodeCaptureAttribute', (100, 1300), label="Path corners", domain='POINT')
    for name, kind, _field in fields:
        cap.capture_items.new(kind, name)
    b.feed(_named_socket(cap.inputs, 'Geometry', cap), path_geo)
    for name, _kind, field in fields:
        b.feed(_named_socket(cap.inputs, name, cap), field)
    C = {name: _named_socket(cap.outputs, name, cap) for name, _kind, _field in fields}
    b.corner_parts = dict(capture=cap, C=C, widen=widen)       # (version 12) _track_and_banking leans the points
    unmark = b.node('GeometryNodeRemoveAttribute', (300, 1300))
    b.feed(unmark.inputs['Geometry'], _named_socket(cap.outputs, 'Geometry', cap))
    unmark.inputs['Name'].default_value = CORNER_RING
    corners = unmark.outputs['Geometry']
    ng.links.remove(c2m.inputs['Curve'].links[0])
    b.feed(c2m.inputs['Curve'], corners)

    # --- each mesh point: where it is in the cross-section (x sideways, y upright, before the radius), as swept
    swept = b.node('GeometryNodeInputPosition', (600, 1300)).outputs['Position']
    out = b.vmath('SUBTRACT', swept, C['Point'], (750, 1300))
    section = b.node('GeometryNodeCaptureAttribute', (900, 1000), label="Cross-section", domain='POINT')
    kept = [('X', 'FLOAT', b.math('DIVIDE', dot(out, C['Sideways']), C['Radius'])),
            ('Y', 'FLOAT', b.math('DIVIDE', dot(out, C['Upright']), C['Radius'])), ('Swept', 'VECTOR', swept)]
    for name, kind, _field in kept:
        section.capture_items.new(kind, name)
    b.feed(_named_socket(section.inputs, 'Geometry', section), c2m.outputs['Mesh'])
    for name, _kind, field in kept:
        b.feed(_named_socket(section.inputs, name, section), field)
    S = {name: _named_socket(section.outputs, name, section) for name, _kind, _field in kept}
    b.corner_parts.update(S=S, corners=corners)

    def on_corner(point, corner_sideways, corner_upright):
        """This point's place in the cross-section, on the corner whose ring stands at `point`."""
        return add(point, scale(corner_sideways, S['X']), scale(corner_upright, S['Y']))

    # --- the corner's own ring: widened sideways onto the line where its two spans meet
    widened = b.node('GeometryNodeSetPosition', (1100, 1000), label="Widen corner rings")
    b.feed(widened.inputs['Geometry'], _named_socket(section.outputs, 'Geometry', section))
    b.feed(widened.inputs['Selection'], b.math('GREATER_THAN', C['Sharp'], 0.5))
    b.feed(widened.inputs['Position'], on_corner(C['Point'], C['Corner Sideways'], C['Corner Upright']))

    # --- how many rings each side of a corner can pass it: the cross-section's reach, leant over by the sharpest turn
    def most(geometry, value, y):
        n = b.node('GeometryNodeAttributeStatistic', (900, y), data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Geometry'], geometry)
        b.feed(_named_socket(n.inputs, 'Attribute', n), value)
        return _named_socket(n.outputs, 'Max', n)
    reach = most(c2m.outputs['Mesh'], b.math('ABSOLUTE', dot(out, C['Sideways'])), 1600)
    leant = most(path_geo, lean, 1800)                  # path_geo still carries the mark
    rings = b.math('MINIMUM', b.math('MULTIPLY', b.math('GREATER_THAN', leant, 0.0), b.math('ADD', b.math(
        'CEIL', b.math('DIVIDE', b.math('MULTIPLY', reach, leant), b.math('MAXIMUM', spacing, 0.0001))), 2.0)),
        MITRE_REACH)

    # --- the rings beside a corner: a point past the plane of the first corner ahead of its ring, or of the first
    # one behind, goes onto that corner (a corner further on is another span's: its plane says nothing about this one)
    HELD, MET = '_ps1_path_held', {1.0: '_ps1_path_corner_ahead', -1.0: '_ps1_path_corner_behind'}

    def flag(geometry, name, selection, value, loc):
        n = b.node('GeometryNodeStoreNamedAttribute', loc, data_type='BOOLEAN', domain='POINT')
        n.inputs['Name'].default_value = name
        b.feed(n.inputs['Geometry'], geometry)
        if selection is not None:
            b.feed(n.inputs['Selection'], selection)
        n.inputs['Value'].default_value = value
        return n.outputs['Geometry']

    def unset(name, loc):
        n = b.node('GeometryNodeInputNamedAttribute', loc, data_type='BOOLEAN')
        n.inputs['Name'].default_value = name
        return b.math('LESS_THAN', n.outputs['Attribute'], 0.5)

    # (version 10) held outward from the corner only: a point goes onto the corner only if the same place on the
    # ring nearer the corner went too. Past a tight bend made sharp the path goes on turning, and a ring two rows on
    # swung its inside back behind the corner's plane while the ring between stood clear: held alone, it folded the
    # wall over that ring (edges shared by three faces). Curve to Mesh lays the mesh out one cross-section spline at a
    # time, ring by ring, so the same place on the next ring is that spline's point count away (stored on the profile
    # before the sweep, SECTION)
    CHAIN = {1.0: '_ps1_path_held_ahead', -1.0: '_ps1_path_held_behind'}
    SECTION = '_ps1_path_section_points'
    profile_link = c2m.inputs['Profile Curve'].links[0]
    profile = profile_link.from_socket
    ng.links.remove(profile_link)
    b.feed(c2m.inputs['Profile Curve'], _store(b, profile, SECTION, 'FLOAT',
                                               b.node('GeometryNodeSplineLength', (200, -1200)).outputs['Point Count'],
                                               (300, -1000)))
    P = _attr(b, SECTION, 'FLOAT', (900, 2400))
    vertex = b.node('GeometryNodeInputIndex', (900, 2850)).outputs['Index']
    free = widened.outputs['Geometry']
    for k, name in enumerate((HELD, MET[1.0], MET[-1.0], CHAIN[1.0], CHAIN[-1.0])):
        free = flag(free, name, None, False, (1150 + 50 * k, 1000))
    free = _store(b, free, FRAME, 'FLOAT', C['Index'], (1400, 900))      # (version 12) each point on its own ring
    zone_in = b.node('GeometryNodeRepeatInput', (1400, 1000))
    zone_out = b.node('GeometryNodeRepeatOutput', (2800, 1000))
    zone_in.pair_with_output(zone_out)
    b.feed(zone_in.inputs['Iterations'], rings)
    b.feed(zone_in.inputs['Geometry'], free)
    step = b.math('ADD', zone_in.outputs['Iteration'], 1.0)
    held = zone_in.outputs['Geometry']
    last = b.math('SUBTRACT', C['Points'], 1.0)
    # a point within MITRE_MARGIN of a row short of the plane goes too: left there it would stand a hair from the
    # corner's own point, too far to be merged and near enough to be a T-junction
    near = b.math('MULTIPLY', spacing, -MITRE_MARGIN)
    for way in (1.0, -1.0):                                               # the corner ahead, then the corner behind
        y = 1300 if way > 0 else 400
        raw = b.math('ADD', C['Place'], b.math('MULTIPLY', step, way))
        inside = b.math('MULTIPLY', b.math('GREATER_THAN', raw, -0.5), b.math('LESS_THAN', raw, b.math('ADD', last, 0.5)))
        round_the_loop = b.math('MULTIPLY', C['Cyclic'], b.math('LESS_THAN', step, C['Points']))
        there = b.math('ADD', b.math('SUBTRACT', C['Index'], C['Place']),
                       b.math('FLOORED_MODULO', raw, b.math('MAXIMUM', C['Points'], 1.0)))

        def at(value, yy):
            n = b.node('GeometryNodeSampleIndex', (1700, yy), data_type='FLOAT_VECTOR', domain='POINT')
            b.feed(n.inputs['Geometry'], corners)
            b.feed(n.inputs['Value'], value)
            b.feed(n.inputs['Index'], there)
            return n.outputs['Value']
        plane = at(C['Across'], y)
        point = at(C['Point'], y + 150)
        past = dot(b.vmath('SUBTRACT', S['Swept'], point, (1850, y + 150)), plane, (2000, y))
        meets = b.math('MULTIPLY', b.math('MULTIPLY', b.math('MAXIMUM', inside, round_the_loop),
                                          unset(MET[way], (1700, y + 600))),
                       b.math('MULTIPLY', b.math('GREATER_THAN', dot(plane, plane), 0.5),
                              b.math('LESS_THAN', C['Sharp'], 0.5)))      # a corner's own ring stays on its mitre
        nearer_place = b.math('ADD', C['Place'], way)
        wraps = b.math('SUBTRACT', b.math('GREATER_THAN', nearer_place, b.math('SUBTRACT', C['Points'], 0.5)),
                       b.math('LESS_THAN', nearer_place, -0.5))              # 1 past the last ring, -1 before the first
        nearer = b.math('ADD', vertex, b.math('MULTIPLY', P, b.math('SUBTRACT', way,
                                                                    b.math('MULTIPLY', wraps, C['Points']))))
        chained = b.node('GeometryNodeFieldAtIndex', (1700, y + 900), data_type='FLOAT', domain='POINT')
        b.feed(chained.inputs['Index'], nearer)
        b.feed(chained.inputs['Value'], _attr(b, CHAIN[way], 'FLOAT', (1500, y + 900)))
        outward = b.math('MAXIMUM', b.math('LESS_THAN', step, 1.5), chained.outputs['Value'])
        moves = b.math('MULTIPLY', b.math('MULTIPLY', b.math('MULTIPLY', meets, unset(HELD, (1700, y + 750))),
                                          b.math('GREATER_THAN', b.math('MULTIPLY', past, way), near)),
                       b.math('GREATER_THAN', outward, 0.5))
        hold = b.node('GeometryNodeSetPosition', (2200, y), label="Hold behind the corner")
        b.feed(hold.inputs['Geometry'], held)
        b.feed(hold.inputs['Selection'], moves)
        b.feed(hold.inputs['Position'], on_corner(point, at(C['Corner Sideways'], y + 300),
                                                  at(C['Corner Upright'], y + 450)))
        # the chain first: `moves` asks that the point is not held yet, so it reads false once HELD is set
        moved = _store(b, hold.outputs['Geometry'], FRAME, 'FLOAT', there, (2250, y + 150), selection=moves)
        held = flag(flag(flag(moved, CHAIN[way], moves, True, (2300, y)), HELD, moves, True,
                         (2400, y)), MET[way], meets, True, (2600, y))
    b.feed(zone_out.inputs['Geometry'], held)
    done = zone_out.outputs['Geometry']
    for k, name in enumerate((HELD, MET[1.0], MET[-1.0], CHAIN[1.0], CHAIN[-1.0], SECTION)):
        n = b.node('GeometryNodeRemoveAttribute', (3000 + 150 * k, 1000))
        b.feed(n.inputs['Geometry'], done)
        n.inputs['Name'].default_value = name
        done = n.outputs['Geometry']
    b.corner_parts['done'] = done
    return done


def ensure_path_group(tile=2.048):
    from . import node_cache
    for ng in bpy.data.node_groups:
        if (ng.name.startswith(PATH_GROUP) and ng.get("ps1_version") == PATH_GROUP_VERSION
                and node_cache.reusable_output(ng) and captures_wired(ng)):
            path_menu_expanded(ng)
            return ng
    return build_path_group(tile)


def path_menu_expanded(ng):
    """Blender 5.2: a Path group from before shows its Profile menu as buttons too (an interface flag: nothing is
    rebuilt and no value changes)."""
    for item in ng.interface.items_tree:
        if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.socket_type == 'NodeSocketMenu' \
                and not item.menu_expanded:
            item.menu_expanded = True


def path_profile_name(mod):
    """The name of a path modifier's profile ('Flat', 'Ledge', ...), or None."""
    ident = _iface_identifier(mod.node_group, "Profile")
    if ident is None:
        return None
    return gn_get(mod, ident)                             # the menu input holds its item's name


def set_path_input(mod, name, value):
    ident = _iface_identifier(mod.node_group, name)
    if ident is None:
        return False
    core().gn_set(mod, ident, value)
    return True


def get_path_modifier(ob):
    if ob is None:
        return None
    for m in ob.modifiers:
        if m.type == 'NODES' and m.node_group and m.node_group.get("ps1_version") is not None:
            return m
    return None


def add_path_modifier(ob, tile, profile='Flat', width_tiles=2.0, width_segments=0):
    ng = ensure_path_group(tile)
    mod = ob.modifiers.new("PS1 Path", 'NODES')
    mod.node_group = ng
    ps1_modifier_ui(mod)
    set_path_input(mod, "Profile", profile)
    for name, val in (("Width", width_tiles * tile), ("Height", 1.0 * tile),
                      ("Segment Length", 1.0 * tile), ("Width Segments", width_segments),
                      ("UV Tile Size", 1.0 * tile), ("Ground Search Height", 12.0 * tile),
                      ("Merge Distance", 1e-4 * tile), ("Lip Height", 0.25 * tile), ("Bank Ease", 3.0 * tile)):
        set_path_input(mod, name, val)
    try:                                   # Tint starts at this file's neutral grey: 0.5 in PS1 x2, 1.0 direct
        neutral = 0.5 if bpy.context.scene.ps1_settings.encoding == 'PS1' else 1.0
    except AttributeError:
        neutral = 0.5
    set_path_input(mod, "Tint", (neutral, neutral, neutral, 1.0))
    set_path_roles(mod, *PATH_ROLES.get(profile, PATH_ROLES["Flat"]))
    try:                                   # as every new live piece: the scene's Atlas Material, else the greybox
        st = bpy.context.scene.ps1_settings
        set_path_input(mod, "Material", st.atlas_material or ensure_preview_material(st.colour_attr, st.encoding))
    except AttributeError:
        pass
    if ob.type == 'CURVE':
        ob.data.twist_mode = 'Z_UP'
    return mod


def set_path_roles(mod, top, side):
    """Give a path's faces facing up the role `top` and the rest `side` (role names, contract.ROLES)."""
    set_path_input(mod, "Top Role", contract.ROLES.index(top))
    set_path_input(mod, "Side Role", contract.ROLES.index(side))


def keep_path_look(ob, mod):
    """A path brought up to version 7 shows the material it showed before (its first slot's, or none) and gets its
    profile's surface roles, a river's water water, so an older file looks the same until Convert to One Atlas."""
    group = mod.node_group
    ident = _iface_identifier(group, "Material") if group is not None else None
    if ident is None:
        return
    if gn_get(mod, ident) is None:
        core().gn_set(mod, ident, ob.material_slots[0].material if len(ob.material_slots) else None)
    if ob.get('ps1_river_water'):
        set_path_roles(mod, 'water', 'water')
        return
    profile = gn_get(mod, _iface_identifier(group, "Profile"))
    set_path_roles(mod, *PATH_ROLES.get(str(profile), PATH_ROLES["Flat"]))


def add_path(context, profile='Flat', width=2.0, width_segments=0, length=8.0):
    """A new Bezier at the 3D cursor with the PS1 Path geometry nodes (the retired Add PS1 Path command's build; the
    sidebar makes paths with Make from Curve › Path, Ledge or Trough). Returns the object; tests and tools use it."""
    _to_object_mode(context)
    t = tile_size(context)
    cu = bpy.data.curves.new("PS1_Path", 'CURVE')
    cu.dimensions = '3D'
    cu.twist_mode = 'Z_UP'
    cu.resolution_u = 12
    sp = cu.splines.new('BEZIER')
    L = length * t
    pts = [(0, 0, 0), (L * 0.33, L * 0.15, 0), (L * 0.66, -L * 0.1, 0), (L, 0.05 * L, 0)]
    sp.bezier_points.add(len(pts) - 1)
    for bp, co in zip(sp.bezier_points, pts):
        bp.co = co
        bp.handle_left_type = bp.handle_right_type = 'AUTO'
    ob = bpy.data.objects.new("PS1_Path", cu)
    ob.matrix_world = _cursor_matrix(context)
    _link(context, ob)
    add_path_modifier(ob, t, profile.title(), width, width_segments)
    _activate(context, ob)
    return ob


class PS1_OT_path_profile(bpy.types.Operator):
    """Switch the active path's profile"""
    bl_idname = "ps1.path_profile"
    bl_label = "Set Profile"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    profile: StringProperty()

    def execute(self, context):
        mod = get_path_modifier(context.active_object)
        if mod is None:
            return {'CANCELLED'}
        set_path_input(mod, "Profile", self.profile)
        context.active_object.update_tag()
        return {'FINISHED'}


# --- a path too wide for its own curve: where it would overlap itself, said before it is built --------------
_OVERLAP_CACHE = {}
GENTLE_CORNER = math.radians(1.0)   # a guide point whose handles turn the curve at least this much is a sharp corner


def _profile_reach(mod):
    """How far the cross-section reaches either side of the curve (before the curve's radius): half the Width, or the
    Custom Profile's widest point."""
    from .core_nodes import _iface_identifier as ident
    width = gn_get(mod, ident(mod.node_group, "Width")) or 0.0
    if path_profile_name(mod) == 'Custom':
        xs = [x for x, _up in _custom_points(gn_get(mod, ident(mod.node_group, "Custom Profile")))]
        if xs:
            return max(abs(x) for x in xs)
    return 0.5 * width


def _custom_points(pob):
    """A Custom Profile's points as the group reads them: (x, up), up being the object's y + z."""
    if pob is None:
        return []
    if pob.type == 'CURVE':
        return [(p.co.x, p.co.y + p.co.z) for sp in pob.data.splines
                for p in (sp.bezier_points if sp.type == 'BEZIER' else sp.points)]
    if pob.type == 'MESH':
        return [(v.co.x, v.co.y + v.co.z) for v in pob.data.vertices]
    return []


def _profile_rise(mod):
    """How tall the cross-section stands (before the curve's radius): two parts of a path further apart in
    height than this pass over each other, as a bridge does, rather than run into each other."""
    from .core_nodes import _iface_identifier as ident
    group = mod.node_group
    profile = path_profile_name(mod)
    rise = 0.0
    if profile == 'Custom':
        ups = [up for _x, up in _custom_points(gn_get(mod, ident(group, "Custom Profile")))]
        rise = (max(ups) - min(ups)) if ups else 0.0
    elif profile == 'Tube':
        rise = gn_get(mod, ident(group, "Width")) or 0.0
    elif profile in ('Ledge', 'Trough'):
        rise = gn_get(mod, ident(group, "Height")) or 0.0
    elif profile == 'Track':
        rise = (gn_get(mod, ident(group, "Height")) or 0.0) + (gn_get(mod, ident(group, "Lip Height")) or 0.0)
    if ident(group, "Bank Into Bends") is not None and gn_get(mod, ident(group, "Bank Into Bends")):
        # (path group 12) leaning, its outside edge rises and its inside drops by up to the reach times the lean's sine
        lean = min(max(gn_get(mod, ident(group, "Max Bank")) or 0.0, 0.0), math.pi / 2)
        rise += 2.0 * _profile_reach(mod) * math.sin(lean)
    return rise


def _evaluated_splines(curve):
    """Each Bezier or poly spline of a curve as Blender evaluates it: ([(x, y, z, radius, corner)], cyclic), corner
    being True at a guide point where the curve turns sharply (Vector or Free handles pointing different ways, or any
    point of a poly spline). A NURBS spline is left out: its curve does not pass through its points, and the group's
    sharp corners come from guide points (its bends are smooth)."""
    from mathutils.geometry import interpolate_bezier
    out = []
    for sp in curve.splines:
        pts = []
        if sp.type == 'BEZIER':
            bp = list(sp.bezier_points)
            res = max(sp.resolution_u, 1)
            n = len(bp)
            pairs = list(range(n - 1)) + ([n - 1] if sp.use_cyclic_u and n > 1 else [])
            for i in pairs:
                a, b = bp[i], bp[(i + 1) % n]
                seg = interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, res + 1)[:-1]
                for k, q in enumerate(seg):
                    r = a.radius + (b.radius - a.radius) * k / res
                    pts.append((q.x, q.y, q.z, r, k == 0 and _sharp_handles(bp, i, sp.use_cyclic_u)))
            if not sp.use_cyclic_u and bp:
                q = bp[-1]
                pts.append((q.co.x, q.co.y, q.co.z, q.radius, False))
        elif sp.type == 'POLY':
            pts = [(p.co.x, p.co.y, p.co.z, p.radius, True) for p in sp.points]
        else:
            continue
        keep = [p for i, p in enumerate(pts)
                if i == 0 or (p[0] - pts[i - 1][0]) ** 2 + (p[1] - pts[i - 1][1]) ** 2 > 1e-12]
        if len(keep) > 1:
            out.append((keep, bool(sp.use_cyclic_u) and len(keep) > 2))
    return out


def _sharp_handles(bp, i, cyclic):
    """Whether Bezier point i turns the curve sharply: its handles point different ways (Vector handles, or Free ones
    set so), by GENTLE_CORNER or more seen from above. An open spline's ends are no corner."""
    n = len(bp)
    if not cyclic and i in (0, n - 1):
        return False
    p = bp[i]
    u, v = (p.co - p.handle_left).xy, (p.handle_right - p.co).xy
    if u.length < 1e-9:
        u = (p.co - bp[i - 1].co).xy
    if v.length < 1e-9:
        v = (bp[(i + 1) % n].co - p.co).xy
    if u.length < 1e-9 or v.length < 1e-9:
        return False
    return abs(math.atan2(u.x * v.y - u.y * v.x, u.dot(v))) >= GENTLE_CORNER


def _turn(a, b, c):
    """The turn at b, seen from above, in radians (positive to the left), and whether both spans have length."""
    u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
    if math.hypot(*u) < 1e-12 or math.hypot(*v) < 1e-12:
        return 0.0, False
    return math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1]), True


def _straighten(pts, cyclic, reach, left=None):
    """_straighten_tight_bends in Python: each run of points bending tighter than TIGHT_BEND times the reach becomes
    the one point where the lines into and out of it meet (a corner). A run left as it was (its lines do not meet ahead
    of it) is added to `left` as one of its points."""
    n = len(pts)
    if n < 3:
        return pts

    def unit(v):
        d = math.hypot(*v)
        return (v[0] / d, v[1] / d) if d > 1e-9 else (0.0, 0.0), d
    tight = [False] * n
    for i in range(n):
        if not cyclic and i in (0, n - 1):
            continue
        a, la = unit((pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
        c, lc = unit((pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]))
        angle = math.acos(max(-1.0, min(1.0, a[0] * c[0] + a[1] * c[1])))
        tight[i] = angle > 0.01 and 0.5 * (la + lc) / angle < reach * pts[i][3] * TIGHT_BEND
    runs, i = [], 0
    while i < n:
        if tight[i] and (i == 0 or not tight[i - 1]):
            j = i
            while j + 1 < n and tight[j + 1]:
                j += 1
            runs.append((i, j))
            i = j + 1
        else:
            i += 1
    drop, moved = set(), {}
    for s, e in runs:
        before, after = (s - 1) % n, (e + 1) % n
        d_in, _l = unit((pts[s][0] - pts[before][0], pts[s][1] - pts[before][1]))
        d_out, _l = unit((pts[after][0] - pts[e][0], pts[after][1] - pts[e][1]))
        turn = d_in[0] * d_out[1] - d_in[1] * d_out[0]
        if abs(turn) <= 0.25:
            if left is not None and e > s:
                left.append(pts[(s + e) // 2][:2])         # a short run turning that little folds by a hair
            continue
        gap = (pts[after][0] - pts[before][0], pts[after][1] - pts[before][1])
        ahead = (gap[0] * d_out[1] - gap[1] * d_out[0]) / turn
        back = (gap[0] * d_in[1] - gap[1] * d_in[0]) / turn
        if ahead <= 0 or back >= 0:
            if left is not None:
                left.append(pts[(s + e) // 2][:2])
            continue
        mid = s + (e - s + 2) // 2 - 1
        q = pts[mid]
        moved[mid] = (pts[before][0] + d_in[0] * ahead, pts[before][1] + d_in[1] * ahead, q[2], q[3], True)
        drop.update(k for k in range(s, e + 1) if k != mid)
    return [moved.get(i, p) for i, p in enumerate(pts) if i not in drop]


def _is_corner(pts, i, cyclic, reach=0.0, row=0.0):
    """Whether the group mitres point i: any point turning more than SHARP_TURN_COS allows, or a guide's sharp point
    (or a tight bend made one) whose mitre reaches CORNER_ROW_SHARE of a row. An open curve's ends are no corner."""
    n = len(pts)
    if not cyclic and i in (0, n - 1):
        return False
    turn, ok = _turn(pts[i - 1], pts[i], pts[(i + 1) % n])
    if not ok:
        return False
    if abs(turn) > math.acos(SHARP_TURN_COS):
        return True
    return bool(pts[i][4]) and abs(turn) >= GENTLE_CORNER and \
        reach * pts[i][3] * math.tan(abs(turn) / 2) > CORNER_ROW_SHARE * row


def _bends_only(pts, cyclic):
    """The curve without the points in the middle of a straight run."""
    n = len(pts)
    keep = []
    for i in range(n):
        if not cyclic and i in (0, n - 1):
            keep.append(i)
            continue
        turn, ok = _turn(pts[i - 1], pts[i], pts[(i + 1) % n])
        if ok and abs(turn) > 1e-6:
            keep.append(i)
    if len(keep) < (3 if cyclic else 2):
        return pts
    return [pts[i] for i in keep]


def _mitred_sides(pts, cyclic, reach):
    """The path's two edges at `reach`, mitred at every point as the group mitres its corners: {1: left, -1: right}
    and the spans between the points."""
    n = len(pts)
    spans = [(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]) for i in range(n if cyclic else n - 1)]
    units = []
    for v in spans:
        d = math.hypot(*v) or 1.0
        units.append((v[0] / d, v[1] / d))
    sides = {1: [], -1: []}
    for i in range(n):
        into = units[i - 1] if (i > 0 or cyclic) else units[0]
        out = units[i] if i < len(units) else units[-1]
        # as the group: the cross-section stands square to the tangent (the two spans' directions added), widened by
        # 1 / the cosine of half the turn, at most MITRE_LIMIT times
        t = (into[0] + out[0], into[1] + out[1])
        size = math.hypot(*t)
        t = (t[0] / size, t[1] / size) if size > 1e-9 else into
        side = (-t[1], t[0])
        c = side[0] * -into[1] + side[1] * into[0]       # the cosine of half the turn
        widen = 1.0 / max(c, 1.0 / MITRE_LIMIT)
        m = (side[0] * widen, side[1] * widen)
        for s in (1, -1):
            sides[s].append((pts[i][0] + s * reach * pts[i][3] * m[0], pts[i][1] + s * reach * pts[i][3] * m[1]))
    return sides, spans


def _crossing(a, b, c, d):
    def cross(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if max(a[0], b[0]) < min(c[0], d[0]) or max(c[0], d[0]) < min(a[0], b[0]) \
            or max(a[1], b[1]) < min(c[1], d[1]) or max(c[1], d[1]) < min(a[1], b[1]):
        return False
    d1, d2, d3, d4 = cross(c, d, a), cross(c, d, b), cross(a, b, c), cross(a, b, d)
    tiny = 1e-9 * max(abs(d1), abs(d2), abs(d3), abs(d4), 1e-30) + 1e-12
    if min(abs(d1), abs(d2), abs(d3), abs(d4)) <= tiny:
        return False                     # touching at an end: two neighbouring spans, or the end cap's corner
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def _overlaps(splines, reach, rise=0.0, row=0.0):
    """Where a path of this reach runs over itself: (what, (x, y)), or None when it is clean. `what` is 'corner' (a
    corner turning back further than its mitre can be widened, about 150 degrees: it folds at any width), 'corners'
    (two corners whose mitres reach past each other along the span between them: a U narrower than the path, two
    corners closer than its width), 'bend' (a bend too tight to make one corner) or 'crossing' (two parts of the path
    further apart along it than its width, and within `rise` of each other in height, whose edges cross: legs of a U
    drawn smooth, a spiral, or the curve crossing itself)."""
    edges = []
    for raw, cyclic in splines:
        left = []
        pts = _straighten(raw, cyclic, reach, left)
        n = len(pts)
        if n < 2:
            continue
        corner = [_is_corner(pts, i, cyclic, reach, row) for i in range(n)]
        # 1 · a corner turning back past what its mitre can reach folds whatever the width
        for i in range(n):
            if corner[i]:
                turn, _ok = _turn(pts[i - 1], pts[i], pts[(i + 1) % n])
                if math.cos(abs(turn) / 2) < 1 / MITRE_LIMIT:
                    return 'corner', pts[i][:2]
        # 2 · the corners alone: the edge between two of them runs back where their mitres pass each other
        keep = [i for i in range(n) if corner[i] or (not cyclic and i in (0, n - 1))]
        if len(keep) >= (3 if cyclic else 2):
            cp = [pts[i] for i in keep]
            sides, spans = _mitred_sides(cp, cyclic, reach)
            m = len(cp)
            for s in (1, -1):
                o = sides[s]
                for i, v in enumerate(spans):
                    if not cyclic and i in (0, len(spans) - 1):
                        continue            # past an open end the rows close onto the corner: clean
                    a, c = o[i], o[(i + 1) % m]
                    if (c[0] - a[0]) * v[0] + (c[1] - a[1]) * v[1] <= 1e-3 * math.hypot(*v) * reach:
                        return 'corners', ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
        # 3 · a bend still tighter than the reach: it could not be made one corner (a hairpin)
        if left:
            return 'bend', left[0]
        # 4 · the edges of parts of the path whose stretch of path between them is longer than the reach either side,
        # plus how far the mitre of a corner on that stretch reaches along it (nearer, the rows close onto the corner;
        # a straight run is one span, as the group holds the rows along it)
        pts = _bends_only(pts, cyclic)
        n = len(pts)
        sides, spans = _mitred_sides(pts, cyclic, reach)
        along = [0.0]
        for v in spans:
            along.append(along[-1] + math.hypot(*v))
        total = along[-1]
        corners = []                                       # (distance along the path, how far its mitre reaches)
        for i in range(n):
            if _is_corner(pts, i, cyclic, reach, row):
                turn, _ok = _turn(pts[i - 1], pts[i], pts[(i + 1) % n])
                corners.append((along[i], reach * pts[i][3]
                                * min(math.tan(abs(turn) / 2), math.sqrt(MITRE_LIMIT ** 2 - 1))))
        spline = (id(pts), total, cyclic, corners)
        for s in (1, -1):
            for i in range(len(spans)):
                j = (i + 1) % n
                edges.append((sides[s][i], sides[s][j], spline, along[i], along[i + 1],
                              reach * max(pts[i][3], pts[j][3]), 0.5 * (pts[i][2] + pts[j][2])))
        if not cyclic:
            edges.append((sides[1][0], sides[-1][0], spline, 0.0, 0.0, reach * pts[0][3], pts[0][2]))
            edges.append((sides[1][-1], sides[-1][-1], spline, total, total, reach * pts[-1][3], pts[-1][2]))

    def between(spline, lo, hi):
        """The stretch of a spline from distance lo on to hi (round the loop past the end if hi < lo): its length and
        the longest reach of a corner's mitre on it, or reaching into it."""
        _key, total, _cyclic, corners = spline
        length = hi - lo if hi >= lo else hi + total - lo
        longest = 0.0
        for at, d in corners:
            offset = (at - lo) % total if total > 0 else 0.0
            if offset <= length + d or offset >= total - d:
                longest = max(longest, d)
        return length, longest

    # only edges whose boxes share a cell of a grid are compared (comparing every pair took seconds on a long
    # path, on every redraw of the sidebar while its points were dragged)
    if not edges:
        return None
    # cells at least as big as twice the reach, and never so small that the longest edge crosses more than a few
    # dozen of them (the width search tries small reaches: a cell that small made millions of cells)
    longest = max(math.hypot(e[1][0] - e[0][0], e[1][1] - e[0][1]) for e in edges)
    cell = max(max(e[5] for e in edges) * 2.0, longest / 32.0, 1e-6)
    grid = {}
    for k, e in enumerate(edges):
        (ax, ay), (bx, by) = e[0], e[1]
        for gx in range(int(math.floor(min(ax, bx) / cell)), int(math.floor(max(ax, bx) / cell)) + 1):
            for gy in range(int(math.floor(min(ay, by) / cell)), int(math.floor(max(ay, by) / cell)) + 1):
                grid.setdefault((gx, gy), []).append(k)
    seen = set()
    margin = 0.1 * reach
    for members in grid.values():
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                pair = (members[x], members[y])
                if pair in seen:
                    continue
                seen.add(pair)
                p, q = edges[pair[0]], edges[pair[1]]
                if abs(p[6] - q[6]) > rise + margin:
                    continue                # one passes over the other, as a bridge does
                if p[2] is q[2]:
                    first, second = (p, q) if p[3] <= q[3] else (q, p)
                    stretches = [between(p[2], first[4], second[3])]
                    if p[2][2]:
                        stretches.append(between(p[2], second[4], first[3]))        # the other way round the loop
                    near = 2.0 * max(p[5], q[5])
                    if any(length < near + 2.0 * min(longest, (MITRE_LIMIT - 1) * max(p[5], q[5]))
                           for length, longest in stretches):
                        continue
                if _crossing(p[0], p[1], q[0], q[1]):
                    return 'crossing', ((p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2)
    return None


def path_overlap(ob, mod=None):
    """Whether a path is too wide for its curve: (the share of its width that builds clean, the point where it
    overlaps itself, in the curve's space, and what: see _overlaps), or None when it is clean. Two legs of a U closer
    than the Width, two corners whose mitres reach past each other, a hairpin, or the curve crossing itself at one
    height: the swept rows run over each other there, which no build can weld (Check Level Mesh finds tees, hidden
    faces and crossings). Cached on the curve's shape and the profile's size."""
    mod = mod or get_path_modifier(ob)
    if ob is None or ob.type != 'CURVE' or mod is None or mod.node_group is None:
        return None
    reach = _profile_reach(mod)
    if reach <= 0:
        return None
    splines = _evaluated_splines(ob.data)
    rise = _profile_rise(mod) * max((p[3] for pts, _c in splines for p in pts), default=1.0)
    from .core_nodes import _iface_identifier as ident
    row = gn_get(mod, ident(mod.node_group, "Segment Length")) or 0.0
    key = (ob.name, round(reach, 6), round(rise, 6), round(row, 6), tuple((tuple(pts), c) for pts, c in splines))
    if key in _OVERLAP_CACHE:
        return _OVERLAP_CACHE[key]
    found = _overlaps(splines, reach, rise, row)
    result = None
    if found is not None:
        low, high = 0.0, reach
        for _step in range(10):
            mid = 0.5 * (low + high)
            if _overlaps(splines, mid, rise, row) is None:
                low = mid
            else:
                high = mid
        result = (low / reach, found[1], found[0])
    if len(_OVERLAP_CACHE) > 64:
        _OVERLAP_CACHE.clear()
    _OVERLAP_CACHE[key] = result
    return result


def path_overlap_note(ob, mod=None, short=False):
    """What path_overlap found, in words for the Make from Curve report, or as two short lines for the sidebar
    (short=True); '' (or []) when the path is clean. A river's water is left to its channel."""
    found = None if ob is None or ob.get('ps1_river_water') else path_overlap(ob, mod)
    if found is None:
        return [] if short else ''
    mod = mod or get_path_modifier(ob)
    share, (x, y), what = found
    t = tile_size(bpy.context)
    at = f"local XY ({x / t:.3g}, {y / t:.3g}) tiles"
    if what == 'corner' or (share < 0.02 and what != 'crossing'):
        return (["A corner turns back on itself: it runs over itself", "Open that corner out (over 150 degrees now)"]
                if short else
                f"a corner near {at} turns back on itself (over 150 degrees), so the path runs over itself there at "
                "any width; open that corner out")
    if share < 0.02:
        return (["The path crosses itself at one height", "Move one part off the other, or lift it clear"]
                if short else
                f"the path crosses itself near {at} at about one height, which no build can weld; move one part "
                "off the other, or raise it clear over the other as a bridge")
    if path_profile_name(mod) == 'Custom':
        fit = f"with its profile under {share:.0%} of its size"
    else:
        from .core_nodes import _iface_identifier as ident
        fit = f"under {share * (gn_get(mod, ident(mod.node_group, 'Width')) or 0.0) / t:.2g} tiles wide"
    if short:
        return ["Possible overlap at this width", f"Try {fit} or spread the points apart"]
    return (f"the path may be too wide for its curve near {at}. Try {fit} or spread the points apart. "
            "Use Check Before Baking in Object Mode to inspect the generated faces")
