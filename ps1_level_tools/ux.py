# SPDX-License-Identifier: GPL-3.0-or-later
"""Getting back to settings, help on every panel, and right-click access to Edit Mode tools.

Blender's Adjust Last Operation panel (F9) belongs to the most recent action only: select or
click anything else and it is gone. The generators already record their settings on what they
make (the recipe). This module turns that record into a way back:

* Adjust Settings... reopens the tool's own settings, filled in from the selected object's
  recipe. Rebuild runs the tool again as a new version of that object; F9 then works again.
  It is in a small box at the top of the PS1 sidebar and in the Object Mode right-click menu.
* Every PS1 panel header gets a ? button that opens that panel's page in the offline Tool Guide.
* Mesh Edit Mode and live-guide Edit Mode right-click menus get a PS1 submenu.

prepare() must run before the other modules register their classes: Blender only notices an
operator's invoke() or a panel's header drawing if they exist when the class is registered.
"""
import functools
import json
from pathlib import Path

import sys

import bpy
from bpy.props import BoolProperty, StringProperty

from . import contract

ADJUST_PROP = 'ps1_adjust'
# Rebuilt from the active output (its recorded source) without a separate Rebuild setting.
ACTIVE_REBUILD = set()
# Have their own persistent settings elsewhere, or nothing worth adjusting.
NOT_ADJUSTABLE = {'ps1.spline_shape_bake', 'ps1.live_bridge_bake', 'ps1.bake_mesh'}
# Panels shown only with Preferences > Show Advanced Panels. Shape Modifiers is the only one left; the
# others (Skin Caves, Mountains & Steps and the old LoopTools join) were retired after their jobs moved elsewhere.
ADVANCED_PANELS = ('PS1_PT_shape_modifiers',)
# Panels whose buttons add or rebuild whole pieces. They step aside while a mesh is being edited
# unless Preferences > Show Object Mode Panels in Edit Mode is on. Curve Edit Mode is unchanged.
OBJECT_MODE_PANELS = ('PS1_PT_start_here', 'PS1_PT_planner', 'PS1_PT_plan_construction',
                      'PS1_PT_plan_connections', 'PS1_PT_plan_output', 'PS1_PT_plan_feedback', 'PS1_PT_ground',
                      'PS1_PT_setpieces', 'PS1_PT_kits', 'PS1_PT_curves_first', 'PS1_PT_curves',
                      'PS1_PT_paths', 'PS1_PT_shape_modifiers')
REBUILD_TIP = ("Build the selected piece again with the settings it was made with, from its recorded sources "
               "(after you change a source curve or guide, for example)")
ADJUST_TIP = "Open the settings the selected piece was made with; change them and press Rebuild to build it again"
GUIDE = Path(__file__).parent / 'docs'


def _package():
    return __package__


def _subclasses(base):
    out, todo = [], [base]
    while todo:
        for s in todo.pop().__subclasses__():
            out.append(s)
            todo.append(s)
    return out


def _ours(cls):
    return getattr(cls, '__module__', '').split('.')[:-1] == _package().split('.') or \
        getattr(cls, '__module__', '') == _package()


def _annotations(cls):
    out = {}
    for k in reversed(cls.__mro__):
        out.update(getattr(k, '__annotations__', {}) if '__annotations__' in vars(k) else {})
    return out


def _is_adjustable_class(cls):
    idname = getattr(cls, 'bl_idname', '')
    if not idname.startswith('ps1.') or idname in NOT_ADJUSTABLE:
        return False
    return 'rebuild' in _annotations(cls) or idname in ACTIVE_REBUILD


def page_name(panel_cls):
    return panel_cls.__name__.lower()


def _wrap_invoke(cls):
    current = getattr(cls, 'invoke', None)
    if getattr(current, '_ps1_adjust', False):
        return

    def invoke(self, context, event):
        if getattr(self, ADJUST_PROP, False):
            wm = context.window_manager
            return wm.invoke_props_dialog(self, width=420, title='Adjust: ' + self.bl_label,
                                          confirm_text='Rebuild')
        if current is not None:
            return current(self, context, event)
        return self.execute(context)
    invoke._ps1_adjust = True
    cls.invoke = invoke


def _keep_mode_when_refused(cls):
    """A tool that refuses changes nothing, the mode included: one that left Edit Mode to look at the object and then
    cancelled puts that mode back."""
    execute = getattr(cls, 'execute', None)
    if execute is None or getattr(execute, '_ps1_keeps_mode', False):
        return

    @functools.wraps(execute)
    def keep_mode(self, context):
        before = context.view_layer.objects.active
        name, mode = (before.name, before.mode) if before is not None else ('', 'OBJECT')
        result = execute(self, context)
        if mode != 'OBJECT' and 'CANCELLED' in result:
            active = context.view_layer.objects.active
            if active is not None and active.name == name and active.mode == 'OBJECT':
                bpy.ops.object.mode_set(mode=mode)
        return result
    keep_mode._ps1_keeps_mode = True
    cls.execute = keep_mode


def _help_header(cls):
    if getattr(getattr(cls, 'draw_header_preset', None), '_ps1_help', False):
        return
    page = page_name(cls)

    def draw_header_preset(self, context):
        from .ux_workshop_links import topic_for_panel
        self.layout.operator('ps1.open_workshop_lesson', text='', icon='BOOKMARKS', emboss=False).topic = topic_for_panel(page)
        op = self.layout.operator('ps1.open_tool_page', text='', icon='QUESTION', emboss=False)
        op.page = page
    draw_header_preset._ps1_help = True
    cls.draw_header_preset = draw_header_preset


def make_adjustable(cls):
    """Give one recipe tool the hidden Adjust flag and the invoke that opens its settings."""
    if not _is_adjustable_class(cls):
        return
    own = cls.__dict__.get('__annotations__')
    if own is None:
        own = {}
        cls.__annotations__ = own
    own.setdefault(ADJUST_PROP, BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'}))
    _wrap_invoke(cls)
    _rebuild_tooltip(cls)


def _rebuild_tooltip(cls):
    """A Rebuild or Adjust button runs the tool that made the piece, so by default it would show that
    tool's own tooltip ("Add a tower at the 3D cursor..."). Say what the button does instead."""
    if 'description' in cls.__dict__:
        return

    def description(klass, context, properties):
        if getattr(properties, ADJUST_PROP, False):
            return ADJUST_TIP
        if getattr(properties, 'rebuild', False):
            return REBUILD_TIP
        return ''                     # empty: Blender shows the tool's own description
    cls.description = classmethod(description)


def _advanced_only(cls):
    """Hide a specialist panel unless Preferences > Show Advanced Panels is on."""
    if getattr(cls, 'ps1_advanced', False):
        return
    own_poll = cls.__dict__.get('poll')

    def poll(klass, context):
        if not core().advanced_shown(context):
            return False
        return True if own_poll is None else own_poll.__func__(klass, context)
    cls.poll = classmethod(poll)
    cls.ps1_advanced = True


def _object_mode_only(cls):
    """Hide a panel that adds whole pieces while a mesh is being edited, unless the preference keeps it."""
    if getattr(cls, 'ps1_object_mode', False):
        return
    own_poll = cls.__dict__.get('poll')

    def poll(klass, context):
        if not core().object_panels_shown(context):
            return False
        return True if own_poll is None else own_poll.__func__(klass, context)
    cls.poll = classmethod(poll)
    cls.ps1_object_mode = True


def core():
    return sys.modules[_package()]


def prepare():
    """Give recipe tools the Adjust flag and panels their ? button. Call before registering."""
    core()._modules()           # every tool's class has to exist before the classes are gone through
    from . import tracer  # noqa: F401  (registered by the planner, not a module of its own in that list)
    from .authoring import INTERNAL_CREATORS
    for cls in _subclasses(bpy.types.Operator):
        if _ours(cls):
            if getattr(cls,'bl_idname','') in INTERNAL_CREATORS:
                cls.bl_options=set(getattr(cls,'bl_options',set()))|{'INTERNAL'}
            from .tooltip_catalog import get_operator_tooltip
            tip = get_operator_tooltip(getattr(cls, 'bl_idname', ''), cls.__dict__.get('__doc__') or '')
            if tip:
                cls.bl_description = tip
            _keep_mode_when_refused(cls)
            make_adjustable(cls)
    for cls in _subclasses(bpy.types.Panel):
        if _ours(cls) and getattr(cls, 'bl_category', '') == 'PS1 Tools':
            order={'PS1_PT_start_here':0,'PS1_PT_selected_output':1,'PS1_PT_finder':2,
                   'PS1_PT_ground':3,'PS1_PT_edit_shapes':4,'PS1_PT_curves_first':5,
                   'PS1_PT_setpieces':6,'PS1_PT_kits':7,'PS1_PT_mesh_workshop':8,
                   'PS1_PT_reference':9,'PS1_PT_units':10,'PS1_PT_shape_modifiers':11,'PS1_PT_planner':12,
                   'PS1_PT_curves':13,'PS1_PT_atlas':14,'PS1_PT_finish':15,'PS1_PT_corpus':16,'PS1_PT_object_details':17}
            if cls.__name__ in order:cls.bl_order=order[cls.__name__]
            _help_header(cls)
            if cls.__name__ in ADVANCED_PANELS:
                _advanced_only(cls)
            if cls.__name__ in OBJECT_MODE_PANELS:
                _object_mode_only(cls)


# ---------------------------------------------------------------------------
# Adjust Settings

def adjustable(ob):
    """The tool that made ob, when it can be reopened with ob's settings; else None."""
    if ob is None:
        return None
    idname = ob.get('ps1_op')
    if not idname or idname in NOT_ADJUSTABLE or ob.get('ps1_starter_root') or ob.get('ps1_starter_part'):
        return None
    mod, _, name = idname.partition('.')
    try:
        rna = getattr(getattr(bpy.ops, mod), name).get_rna_type()
    except (AttributeError, KeyError):
        return None
    return rna if ADJUST_PROP in rna.properties else None


def adjust_button(layout, ob, text='Adjust Settings...'):
    rna = adjustable(ob)
    if rna is None:
        return None
    op = layout.operator(ob['ps1_op'], text=text, icon='PREFERENCES')
    for k, v in json.loads(ob.get('ps1_recipe', '{}')).items():
        try:
            setattr(op, k, v)
        except (AttributeError, TypeError, ValueError):
            pass
    if 'rebuild' in rna.properties:
        op.rebuild = True
    setattr(op, ADJUST_PROP, True)
    return op


class PS1_PT_selected_output(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'PS1 Tools'
    bl_parent_id = 'PS1_PT_main'
    bl_label = 'Selected Piece'
    bl_order = -2

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and adjustable(context.active_object) is not None

    def draw(self, context):
        lay = self.layout
        ob = context.active_object
        rna = adjustable(ob)
        lay.label(text=f'Made by {rna.name}', icon='TOOL_SETTINGS')
        adjust_button(lay, ob)
        lay.label(text='Reopens its settings at any time.')
        contract.recipe_button(lay, ob, text='Rebuild as Recorded')


# ---------------------------------------------------------------------------
# Tool Guide pages

class PS1_OT_open_tool_page(bpy.types.Operator):
    """Open this panel's page in the offline Tool Guide: what it is for, every button, and where it is taught"""
    bl_idname = 'ps1.open_tool_page'
    bl_label = 'Tool Guide'
    page: StringProperty(default='', options={'HIDDEN'})

    def execute(self, context):
        path = GUIDE / 'tools' / (self.page + '.html')
        if not self.page or not path.is_file():
            path = GUIDE / 'TOOL_GUIDE.html'
        if not path.is_file():
            self.report({'ERROR'}, 'The Tool Guide is missing; reinstall the complete PS1 Level Tools ZIP')
            return {'CANCELLED'}
        return bpy.ops.wm.path_open(filepath=str(path))


# ---------------------------------------------------------------------------
# Right-click menus

class PS1_MT_edit_mesh_tools(bpy.types.Menu):
    bl_label = 'PS1 Tools'

    def draw(self, context):
        from . import mesh_workshop
        mesh_workshop.draw_edit_menu(self.layout, context)


class PS1_MT_edit_guide_tools(bpy.types.Menu):
    bl_label = 'PS1 Guide'

    def draw(self, context):
        lay = self.layout
        lay.operator('ps1.spline_point_height', text='Set Selected Height...', icon='ARROW_LEFTRIGHT')
        lay.operator('ps1.spline_point_height', text='Reset Point Heights').reset = True
        lay.separator()
        lay.operator('ps1.spline_shape_bake', icon='MESH_DATA')


class PS1_MT_edit_build_edges(bpy.types.Menu):
    bl_label = 'Build from Edges'

    def draw(self, context):
        from . import mesh_workshop
        mesh_workshop.draw_buttons(self.layout, mesh_workshop.EDGE_BUILDERS, menu=True)


class PS1_MT_edit_build_faces(bpy.types.Menu):
    bl_label = 'Build from Faces'

    def draw(self, context):
        from . import mesh_workshop
        mesh_workshop.draw_buttons(self.layout, mesh_workshop.FACE_BUILDERS, menu=True)


class PS1_MT_edit_vertices(bpy.types.Menu):
    bl_label = 'Selected Vertices'

    def draw(self, context):
        from . import edit_points, mesh_workshop
        mesh_workshop.draw_buttons(self.layout, edit_points.VERTEX_TOOLS, menu=True)


class PS1_MT_edit_curve_points(bpy.types.Menu):
    bl_label = 'PS1 Points'

    def draw(self, context):
        lay = self.layout
        lay.operator('ps1.curve_points_even', text='Even Out Points...').straighten = False
        lay.operator('ps1.curve_points_even', text='Straighten Points...').straighten = True
        lay.operator('ps1.curve_points_snap', text='Snap Points to Lattice...')
        ob = context.active_object
        if ob is not None and ob.get('ps1_live_asset') in ('live_cave', 'live_tunnel'):
            lay.separator()
            lay.operator('ps1.live_cave_point_size', text='Point Width / Height...')


class PS1_MT_edit_repair(bpy.types.Menu):
    bl_label = 'Repair'

    def draw(self, context):
        from . import mesh_workshop
        mesh_workshop.draw_buttons(self.layout, mesh_workshop.REPAIR_TOOLS, menu=True)


def _object_menu(self, context):
    two_floors = (len(context.selected_objects) == 2
                  and all(o.type == 'MESH' for o in context.selected_objects))
    ob = context.active_object
    curve = ob is not None and ob.type == 'CURVE'
    if adjustable(ob) is None and not two_floors and not curve:
        return
    self.layout.separator()
    if curve:
        # Make from Curve (Convert to... once made) where a curve is right-clicked
        self.layout.menu('PS1_MT_make_from_curve', icon='CURVE_DATA',
                         text='Convert to...' if ob.get('ps1_curve_kind') else 'Make from Curve')
    if adjustable(context.active_object) is not None:
        adjust_button(self.layout, context.active_object, text='Adjust PS1 Settings...')
    if two_floors:
        self.layout.operator('ps1.live_tunnel_between_floors', text='Live Tunnel between Floors...')


def _edit_mesh_menu(self, context):
    self.layout.separator()
    self.layout.menu('PS1_MT_edit_mesh_tools', icon='TOOL_SETTINGS')


def _edit_curve_menu(self, context):
    from . import spline_shapes
    self.layout.separator()
    if spline_shapes.is_shape(context.active_object):
        self.layout.menu('PS1_MT_edit_guide_tools', icon='TOOL_SETTINGS')
    self.layout.menu('PS1_MT_edit_curve_points', icon='CURVE_BEZCURVE')
    ob = context.active_object
    self.layout.menu('PS1_MT_make_from_curve', icon='CURVE_DATA',
                     text='Convert to...' if ob is not None and ob.get('ps1_curve_kind') else 'Make from Curve')


MENUS = (('VIEW3D_MT_object_context_menu', _object_menu),
         ('VIEW3D_MT_edit_mesh_context_menu', _edit_mesh_menu),
         ('VIEW3D_MT_edit_curve_context_menu', _edit_curve_menu))
CLASSES = (PS1_PT_selected_output, PS1_OT_open_tool_page, PS1_MT_edit_mesh_tools, PS1_MT_edit_guide_tools,
           PS1_MT_edit_build_edges, PS1_MT_edit_build_faces, PS1_MT_edit_vertices, PS1_MT_edit_curve_points,
           PS1_MT_edit_repair)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for menu, fn in MENUS:
        target = getattr(bpy.types, menu, None)
        if target is not None:
            target.append(fn)


def unregister():
    for menu, fn in MENUS:
        target = getattr(bpy.types, menu, None)
        if target is not None:
            try:
                target.remove(fn)
            except ValueError:
                pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
