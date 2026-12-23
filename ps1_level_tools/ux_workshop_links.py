"""Contextual Interactive Workshop links and Asset Library registration (`ps1_level_tools/ux_workshop_links.py`).

1. Maps every PS1 sidebar panel, and the current mode and selection, to a lesson in
   `docs/Intelligent UI/index.html`, and opens it at that lesson.
2. Registers the native Live Nodes library for the session,
   without changing a library of the same name that points somewhere else.
"""

from html import escape
import json
from pathlib import Path
import re
import tempfile
import tomllib

import bpy
from bpy.props import StringProperty

DOCS = Path(__file__).resolve().parent / "docs"
WORKSHOP_INDEX = DOCS / "Intelligent UI" / "index.html"

# Topic keys used by panel bookmarks -> Workshop route (lesson id) or a reference page.
WORKSHOP_LESSON_ROUTES = {
    "building_guide": "BUILDING_GUIDE.html",
    "finder": "index.html#finder",
    "live_nodes": "TOOL_GUIDE.html#live-nodes",
    "start_here": "index.html#outdoor-area",
    "setpieces": "index.html#setpieces",
    "footprints_ground": "index.html#footprints",
    "ground": "index.html#ground",
    "live_curves": "index.html#wall",
    "caves": "index.html#cave",
    "paths": "index.html#path-profiles",
    "mountains": "index.html#mountain",
    "deforms": "index.html#lattice",
    "shape_modifiers": "index.html#shape-modifiers",
    "smart_build": "index.html#smart-build",
    "edit_edges": "index.html#terrace",
    "edit_faces": "index.html#fill",
    "shoulders_routes": "index.html#path-shoulders",
    "mesh_workshop": "index.html#review",
    "selected_piece": "index.html#review",
    "materials": "index.html#materials",
    "corrections": "index.html#corrections",
    "uv_tint_atlas": "index.html#lesson-51-viewport-atlas",
    "looptools": "index.html#lesson-52-looptools-shaping",
    "loft": "index.html#lesson-54-loft-bridge",
    "planner": "TOOL_GUIDE.html#plan",
}

# Sidebar panel page (class name, lower case) -> topic. Pages not listed fall back to Start here.
PANEL_TOPICS = {
    "ps1_pt_finder": "finder",
    "ps1_pt_main": "uv_tint_atlas",
    "ps1_pt_atlas": "uv_tint_atlas",
    "ps1_pt_start_here": "start_here",
    "ps1_pt_units": "start_here",
    "ps1_pt_object_details": "selected_piece",
    "ps1_pt_selected_output": "selected_piece",
    "ps1_pt_setpieces": "setpieces",
    "ps1_pt_kits": "footprints_ground",
    "ps1_pt_ground": "ground",
    "ps1_pt_curves_first": "live_curves",
    "ps1_pt_edit_shapes": "edit_edges",
    "ps1_pt_paths": "paths",
    "ps1_pt_curves": "deforms",
    "ps1_pt_shape_modifiers": "shape_modifiers",
    "ps1_pt_mesh_workshop": "mesh_workshop",
    "ps1_pt_finish": "materials",
    "ps1_pt_corpus": "corrections",
    "ps1_pt_looptools_ps1": "looptools",
}

# Lessons the Tutorials button can open for the current mode and selection, with the label it shows.
CONTEXT_LESSONS = {
    "finder": "Find & Create",
    "live-nodes": "Live Nodes controls",
    "section-loft": "Section Loft",
    "wall-bays": "Wall Bays",
    "wall-details": "Arches and supports",
    "wall-variations": "Compact and revise walls",
    "wall-layout": "Edit a gatehouse",
    "piece-clearance": "Fit piece clearance",
    "cliff-landings": "Cliff landings",
    "fit-bends": "Fit tight bends",
    "live-landmarks": "Inspect live landmarks",
    "wall-footings": "Wall and post feet",
    "landing-seams": "Fit a stair or arcade",
    "arch-arcade": "Arch doorways and arcades",
    "rings-banks": "Check a Rings bank",
    "join-clearance": "Fit wall and ledge clearance",
    "outline-clearance": "Separate tight Ground outlines",
    "harbour-court": "Rebake and export Harbour Court",
    "panel-density": "Court walls and arcade decks",
    "stair-collision": "Build a stair collision ramp",
    "level-review": "Check landings and face proportions",
    "wide-turns": "Make room at a gallery turn",
    "low-gate": "Check a route under a low gate",
    "room-margin": "Prepare a floor for Outer Skin",
    "ridge-landing": "Cross a sloping bank and fit a stepped room",
    "join-trials": "Arcade Approach and diagonal joins",
    "large-levels": "Check a large floor before joining",
    "floor-fit": "Upper levels on existing floors",
    "high-pass": "Walk and export High Pass",
    "tower-interior": "Tower interiors and cliff shelves",
    "upper-levels": "Upper galleries and balconies",
    "loop-rooms": "Courtyard and split routes",
    "room-layouts": "Three room layouts",
    "room-network": "Room networks and cliff entrances",
    "interior-route": "Caves, lodges and walls",
    "getting-started": "Start here",
    "lesson-51-viewport-atlas": "Viewport & atlas",
    "cave-floor": "Build a room",

    "wall": "Live walls",
    "bridge": "Live bridge",
    "cave": "Spline caves",
    "curve-points": "Curve points",
    "footprints": "Footprints",
    "heights": "Vertex heights",
    "terrace": "Build from edges",
    "fill": "Build from faces",
    "review": "Inspect a mesh",
}

# A context can open an existing reference instead of inventing a duplicate lesson.
CONTEXT_REFERENCES = {"live-nodes": "TOOL_GUIDE.html#live-nodes"}

REDIRECT = ('<!doctype html><meta charset="utf-8"><title>PS1 Workshop</title>'
            '<meta http-equiv="refresh" content="0;url={href}">'
            '<script>location.replace({js});</script>'
            '<p><a href="{href}">Open the PS1 Workshop lesson</a></p>\n')


def topic_for_panel(page):
    """The Workshop topic for a registered sidebar panel page."""
    if page in PANEL_TOPICS:
        return PANEL_TOPICS[page]
    if 'plan' in page:
        return 'planner'
    return 'start_here'


def _practice_lesson():
    """Identify a checkpoint in either the extension or the separately unpacked learning kit."""
    path = Path(bpy.data.filepath)
    # The kit lives outside the installed add-on. No file lookup on panel redraw.
    practice = path.parent.parent
    if (practice.name == 'practice' and practice.parent.name == 'Intelligent UI'
            and practice.parent.parent.name == 'docs' and path.suffix.lower() == '.blend'):
        return path.parent.name
    return ''


def _individual_wall(ob):
    try:
        settings = json.loads(ob.get('ps1_wall_settings', '{}'))
        return isinstance(settings, dict) and bool(settings.get('side_counts') or settings.get('overrides'))
    except (ValueError, TypeError, RecursionError):
        return False


def _upper_lesson(ob):
    if ob is None:
        return ''
    try:
        record = ob.get('ps1_workshop_edits', '')
        changes = json.loads(record) if isinstance(record, str) and (
            'upper_room' in record or 'wall_balcony' in record) else []
        last = changes[-1] if isinstance(changes, list) and changes else {}
        if isinstance(last, dict) and last.get('operation') in {'upper_room', 'wall_balcony'}:
            tower = last.get('form') == 'TOWER' or last.get('profile') in ('TRIM', 'ROCK')
            return 'tower-interior' if tower else 'upper-levels'
        if ob.get('ps1_op') == 'ps1.upper_room':
            recipe = json.loads(ob.get('ps1_recipe', '{}'))
            return 'tower-interior' if isinstance(recipe, dict) and recipe.get('form') == 'TOWER' else 'upper-levels'
    except (ValueError, TypeError, RecursionError):
        pass
    return ''


def lesson_for_context(context):
    """(lesson id, label) for the current mode and active object: the Tutorials button opens it."""
    ob = getattr(context, 'active_object', None)
    mode = getattr(context, 'mode', 'OBJECT')
    room = cave = None
    if ob is not None and mode in {'OBJECT', 'EDIT_CURVE'}:
        template = ob.get('ps1_live_template')
        room = (template or ob.get('ps1_room_preset')) if ob.get('ps1_live_asset') == 'live_room' else None
        cave = (template or ob.get('ps1_cave_preset')) if ob.get('ps1_live_asset') == 'live_cave' else None
    practice = _practice_lesson()
    if practice in ('floor-fit', 'high-pass', 'large-levels', 'join-trials', 'ridge-landing', 'room-margin', 'low-gate', 'wide-turns'):
        return practice, CONTEXT_LESSONS[practice]
    if ob is not None and ob.get('ps1_high_pass'):
        return 'high-pass', CONTEXT_LESSONS['high-pass']
    upper = _upper_lesson(ob) or practice
    if upper in ('upper-levels', 'tower-interior'):
        return upper, CONTEXT_LESSONS[upper]
    if _practice_lesson() == 'loop-rooms' or room in {'COURTYARD', 'SPLIT_ROUTE'}:
        return 'loop-rooms', CONTEXT_LESSONS['loop-rooms']
    if _practice_lesson() == 'room-layouts' or room in {'WINDING_CHAMBERS', 'HIDDEN_GROTTO', 'SUNKEN_HALL'}:
        return 'room-layouts', CONTEXT_LESSONS['room-layouts']
    if _practice_lesson() == 'room-network' or room in {'ROOM_NETWORK', 'EAVES_HOUSE', 'PORCH_HOUSE'} or cave == 'CRAG_HOLLOW':
        return 'room-network', CONTEXT_LESSONS['room-network']
    if mode == 'EDIT_MESH':
        vert, edge, face = tuple(context.tool_settings.mesh_select_mode)
        lesson = 'fill' if face else 'terrace' if edge else 'heights'
        operators = getattr(getattr(context, 'window_manager', None), 'operators', ())
        if ob is not None and ob.get('ps1_wall_edit_border'):
            lesson = 'wall-layout'
        elif edge and operators and operators[-1].bl_idname == 'PS1_OT_wall_bays':
            settings = getattr(operators[-1], 'properties', None)
            layout = getattr(settings, 'layout_type', '')
            detailed = (layout == 'RUINS' or (layout == 'CUSTOM' and 'B' in getattr(settings, 'pattern', '').upper())
                        or getattr(settings, 'arch', 'SQUARE') != 'SQUARE'
                        or getattr(settings, 'profile', 'PLAIN') != 'PLAIN' or getattr(settings, 'buttress', 0))
            if any(getattr(settings, k, '') for k in ('overrides', 'side_counts', 'copy_style')):
                lesson = 'wall-layout'
            else:
                lesson = 'wall-details' if detailed else 'wall-bays'
        elif edge and _practice_lesson() in {'section-loft', 'wall-bays', 'wall-details', 'cliff-landings', 'interior-route'}:
            lesson = _practice_lesson()
    elif ob is None:
        lesson = 'getting-started'
    elif mode == 'OBJECT' and (practice := _practice_lesson()) in {
            'landing-seams', 'rings-banks', 'join-clearance', 'outline-clearance', 'harbour-court', 'panel-density'}:
        lesson = practice
    elif _practice_lesson() == 'interior-route':
        lesson = 'interior-route'
    elif mode == 'OBJECT' and (
            room in {'GABLED_LODGE', 'HIP_LODGE', 'VAULT_LODGE', 'LINKED_HALLS'}
            or cave in {'ROCK_LINK', 'FORK_CAVE'}):
        lesson = 'interior-route'
    elif mode == 'OBJECT' and _practice_lesson() == 'level-review':
        lesson = 'level-review'
    elif mode == 'OBJECT' and (ob.get('ps1_ramp_source') or _practice_lesson() == 'stair-collision'):
        lesson = 'stair-collision'
    elif mode == 'OBJECT' and ob.get('ps1_op') == 'ps1.build_ground':
        from .ground_ops import ground_fill_of
        lesson = 'outline-clearance' if ground_fill_of(ob) == 'RINGS' else 'ground'
    elif mode == 'OBJECT' and ob.get('ps1_wall_source') is not None:
        topic = _practice_lesson()
        lesson = ('wall-layout' if _individual_wall(ob) or topic == 'wall-layout' else
                  topic if topic in {'wall-details', 'wall-bays'} else 'wall-variations')
    elif ob.get('ps1_live_asset') == 'section_loft':
        lesson = 'section-loft'
    elif mode in {'OBJECT', 'EDIT_CURVE'} and _native_live_selection(ob):
        from .live_from_edges import _get, open_arcade_end
        from .live_node_assets import modifier
        from .guide_clearance import supported, lane_hint
        kind = ob.get('ps1_live_asset')
        if kind == 'arch_arcade' and modifier(ob) and _get(modifier(ob), 'Simple Viaduct', False):
            lesson = 'panel-density'
        elif kind == 'arch_arcade' and ob.get('ps1_attach_to'):
            lesson = 'landing-seams' if open_arcade_end(ob) else 'arch-arcade'
        elif kind == 'stair_flight' and ob.get('ps1_drawn_on_level'):
            lesson = 'landing-seams'
        elif supported(ob) and (kind == 'cliff_walk' or
                                (kind == 'battlement' and lane_hint(ob, ob.get('ps1_piece_tile', 2.048)))):
            lesson = 'join-clearance'
        elif kind in {'battlement', 'fence'} and ob.get('ps1_attach_to'):
            lesson = 'wall-footings'
        elif _practice_lesson() == 'live-landmarks' and kind in {
                'boundary_court', 'arch_arcade', 'radial_pavilion', 'crater_volcano'}:
            lesson = 'live-landmarks'
        elif kind in {'colossus_court', 'arch_arcade'}:
            lesson = 'arch-arcade' if _practice_lesson() == 'arch-arcade' else 'panel-density'
        elif kind in {'crystal_cluster', 'haunted_towers_floating_island'}:
            lesson = 'piece-clearance'
        elif ob.get('ps1_slope_landing') or (kind == 'stepping_stones' and ob.get('ps1_attach_to')):
            lesson = 'cliff-landings'
        elif kind == 'stair_flight' and _practice_lesson() == 'fit-bends':
            lesson = 'fit-bends'
        else:
            lesson = 'live-nodes'
    elif mode == 'EDIT_CURVE':
        bridge = getattr(getattr(ob, 'ps1_live_bridge', None), 'enabled', False)
        cave = ob.get('ps1_live_asset') in ('live_cave', 'live_tunnel')
        shape = getattr(getattr(ob, 'ps1_spline_shape', None), 'enabled', False)
        lesson = 'bridge' if bridge else 'cave' if cave else 'wall' if shape else 'curve-points'
    else:
        from .getting_started import selection_state
        state = selection_state(ob)[0]
        if ob.type == 'CURVE' and getattr(getattr(ob, 'ps1_live_bridge', None), 'enabled', False):
            lesson = 'bridge'
        elif ob.type == 'CURVE' and ob.get('ps1_live_asset') in ('live_cave', 'live_tunnel'):
            lesson = 'cave'
        elif ob.type == 'CURVE' and getattr(getattr(ob, 'ps1_spline_shape', None), 'enabled', False):
            lesson = 'wall'
        elif ob.get('ps1_footprint_key'):
            lesson = 'footprints'
        elif ob.type == 'MESH' and _practice_lesson() in {'section-loft', 'cliff-landings', 'wall-footings'}:
            lesson = _practice_lesson()
        elif state == 'GENERATED' and ob.type == 'MESH':
            lesson = 'review'
        else:
            lesson = 'getting-started'
    return lesson, CONTEXT_LESSONS[lesson]


def _native_live_selection(ob):
    from .live_node_assets import modifier
    return modifier(ob) is not None


def _reference_url(target):
    filename, separator, anchor = target.partition('#')
    uri = (DOCS / filename).as_uri()
    return uri + (separator + anchor if separator else '')


def resolve_workshop_url(topic_key: str) -> str:
    """Resolve a local `file://` URL to the Interactive Workshop for `topic_key`."""
    target = WORKSHOP_LESSON_ROUTES.get(topic_key, "index.html")
    if target.startswith("index.html"):
        anchor = target.partition("#")[2]
        uri = WORKSHOP_INDEX.as_uri()
        return f"{uri}#{anchor}" if anchor else uri
    return _reference_url(target)


def lesson_url(lesson_id: str = "") -> str:
    if lesson_id in CONTEXT_REFERENCES:
        return _reference_url(CONTEXT_REFERENCES[lesson_id])
    uri = WORKSHOP_INDEX.as_uri()
    return f"{uri}#{lesson_id}" if lesson_id else uri


def open_url(url: str):
    """Open a local guide URL, keeping its #lesson anchor.

    Windows opens file:// links through the .html file association, which drops the anchor, so
    every lesson button would land on the first lesson. A small page in Blender's temporary
    folder redirects to the full URL instead; it works the same way on every system."""
    target = url
    if '#' in url:
        folder = Path(bpy.app.tempdir or tempfile.gettempdir())
        anchor = re.sub(r'[^A-Za-z0-9_-]', '_', url.rpartition('#')[2])[:60]
        stub = folder / f'ps1_workshop_lesson_{anchor}.html'
        try:
            stub.write_text(REDIRECT.format(href=escape(url, quote=True), js=json.dumps(url)), encoding='utf-8')
            target = stub.as_uri()
        except OSError:
            pass
    return bpy.ops.wm.url_open(url=target)


def open_lesson(operator, lesson_id: str = ""):
    """Open the offline Workshop at a lesson from an operator; reports and cancels if it is missing."""
    target = DOCS / CONTEXT_REFERENCES[lesson_id].partition('#')[0] if lesson_id in CONTEXT_REFERENCES else WORKSHOP_INDEX
    if not target.is_file():
        operator.report({'ERROR'}, 'The offline tutorial is missing; reinstall the complete PS1 Level Tools ZIP')
        return {'CANCELLED'}
    open_url(lesson_url(lesson_id))
    return {'FINISHED'}


class PS1_OT_search_tutorials(bpy.types.Operator):
    """Search the offline PS1 Workshop by task, tool name or tag"""
    bl_idname = "ps1.search_tutorials"
    bl_label = "Search PS1 Tutorials"

    def execute(self, context):
        return open_lesson(self, 'search')


class PS1_OT_open_workshop_lesson(bpy.types.Operator):
    """Open the matching guided lesson in the offline Interactive Workshop"""
    bl_idname = "ps1.open_workshop_lesson"
    bl_label = "Open Workshop Lesson"

    topic: StringProperty(
        name="Workshop Topic",
        default="start_here",
        description="Lesson topic key inside the Interactive Workshop"
    )

    def execute(self, context):
        route = WORKSHOP_LESSON_ROUTES.get(self.topic, 'index.html')
        target = WORKSHOP_INDEX if route.startswith('index.html') else DOCS / route.partition('#')[0]
        if not target.is_file():
            self.report({'ERROR'}, 'The offline Workshop is missing; reinstall the complete ZIP')
            return {'CANCELLED'}
        open_url(resolve_workshop_url(self.topic))
        self.report({'INFO'}, f"Opened Interactive Workshop ({self.topic})")
        return {'FINISHED'}


def _is_packaged_asset_library(path: Path, folder='assets') -> bool:
    """Identify an earlier installation without claiming a missing or user-owned folder."""
    if path.name != folder or not path.is_dir() or not (path.parent / '__init__.py').is_file():
        return False
    try:
        with (path.parent / 'blender_manifest.toml').open('rb') as manifest:
            metadata = tomllib.load(manifest)
    except (OSError, ValueError):
        return False
    return metadata.get('id') == 'ps1_level_tools' and metadata.get('type') == 'add-on'


LIVE_NODE_LIBRARY_NAME = 'PS1 Live Nodes'


def ensure_live_node_library_registered(assets_dir: Path | None = None) -> bool:
    """Native Object assets use Append so separately dragged curve guides stay independent."""
    if assets_dir is None:
        assets_dir = Path(__file__).resolve().parent / 'live_assets'
    return _ensure_asset_library(assets_dir, LIVE_NODE_LIBRARY_NAME, 'live_assets', 'Library')


def _ensure_asset_library(assets_dir, library_name, folder, suffix):
    if not assets_dir.is_dir():
        return False

    prefs = getattr(bpy.context, "preferences", None)
    if prefs is None or not hasattr(prefs, "filepaths"):
        return False

    libs = prefs.filepaths.asset_libraries
    target_path = str(assets_dir.resolve())

    def set_method(library):
        library.import_method = 'APPEND'

    existing = libs.get(library_name)
    if existing is not None:
        try:
            ours = Path(existing.path).resolve() == assets_dir.resolve()
        except OSError:
            ours = False
        # A missing path may be a disconnected drive, and a copied library .blend may
        # belong to the user's collection. Only migrate an identifiable installation.
        previous_install = _is_packaged_asset_library(Path(existing.path), folder)
        if not ours and previous_install:
            existing.path = target_path
        if ours or previous_install:
            set_method(existing)
            return True

    # Check if already registered under another name pointing to the same directory
    for lib in libs:
        try:
            if Path(lib.path).resolve() == assets_dir.resolve():
                set_method(lib)
                return True
        except OSError:
            continue

    name = library_name if libs.get(library_name) is None else library_name + ' ' + suffix
    added = libs.new(name=name, directory=target_path)
    if added is not None:
        added.name = name
        set_method(added)
    return True


CLASSES = (PS1_OT_open_workshop_lesson, PS1_OT_search_tutorials)


def _draw_tutorial_search(self, _context):
    self.layout.operator(PS1_OT_search_tutorials.bl_idname, icon='VIEWZOOM')
    self.layout.operator(PS1_OT_open_workshop_lesson.bl_idname, text="Illustrated Building Guide", icon='HELP').topic = 'building_guide'


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_help.append(_draw_tutorial_search)
    # Register in this session; Blender controls whether preferences are saved.
    # Stop advertising the retired creation library; only remove our exact path.
    owned=(Path(__file__).resolve().parent/'assets').resolve()
    for lib in list(bpy.context.preferences.filepaths.asset_libraries):
        if Path(bpy.path.abspath(lib.path)).resolve()==owned:
            bpy.context.preferences.filepaths.asset_libraries.remove(lib)
    ensure_live_node_library_registered()


def unregister():
    bpy.types.TOPBAR_MT_help.remove(_draw_tutorial_search)
    for cls in reversed(CLASSES):
        if getattr(cls, 'is_registered', False):
            bpy.utils.unregister_class(cls)
