# SPDX-License-Identifier: GPL-3.0-or-later
"""Correction capture for PS1 Level Tools: Export Correction Bundle saves a built piece's draft beside your edited
version, its recipe and your critique. The piece settings on objects stay registered so older files keep their
recipe and critique (Create Piece, Rebuild Copy and Use Recipe for Next Piece are retired: their five kinds are
Live Cave, spline Cliff, Live Bridge, Stair Flight and Raise Terrace now)."""
import hashlib
import json
import math
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy_extras.io_utils import ExportHelper

from . import geometry
from .package import core


KINDS=[('CAVE','Cave Passage','Faceted interior, flat floor and connected outer mouth'),
       ('CLIFF','Terraced Cliff','Coursed face, usable shelf and broad crown'),
       ('RAMP','Curved Ramp / Bridge','Continuous sloping deck and side walls'),
       ('STAIRS','Curved Stair Flight','Real treads and risers with connected cheek courses'),
       ('PLATFORM','Raised Terrace','Quad-grid top, rounded corners and coursed perimeter')]

PARAMS=('kind','length','width','height','segments','bend','rise','thickness','shelf','flare','roughness','seed',
        'end_width','end_height','bank','sag','peak_height','peak_count')


class PS1_PieceSettings(bpy.types.PropertyGroup):
    kind: EnumProperty(name='Piece',items=KINDS,default='CAVE')
    length: FloatProperty(name='Length (tiles)',default=12,min=.25,max=128)
    width: FloatProperty(name='Width (tiles)',default=4,min=.25,max=64)
    height: FloatProperty(name='Height / Total Rise',default=3,min=.125,max=64)
    segments: IntProperty(name='Segments / Steps',default=10,min=2,max=128)
    bend: FloatProperty(name='Bend',subtype='ANGLE',default=math.radians(45),min=-math.pi,max=math.pi)
    rise: FloatProperty(name='End Elevation (tiles)',default=0,min=-32,max=32)
    thickness: FloatProperty(name='Shell / Deck Depth',default=.6,min=0,max=8,
                             description='Cave: 0 makes an interior-only shell. Ramp: side-wall depth')
    shelf: FloatProperty(name='Cliff Shelf (tiles)',default=2,min=.25,max=16)
    flare: FloatProperty(name='Mouth Flare',default=.2,min=0,max=1)
    roughness: FloatProperty(name='Rock Variation',default=.12,min=0,max=.5)
    seed: IntProperty(name='Seed',default=7,min=0)
    end_width: FloatProperty(name='End Width Multiplier',default=1,min=.25,max=3,
                             description='Narrow or widen toward the exit; 1 keeps the original width')
    end_height: FloatProperty(name='End Height Multiplier',default=1,min=.25,max=3)
    bank: FloatProperty(name='Middle Bank',subtype='ANGLE',default=0,min=-math.pi/4,max=math.pi/4,
                        description='Bank the ramp midsection; both attachment ends remain unbanked')
    sag: FloatProperty(name='Bridge Sag (tiles)',default=0,min=-8,max=8,
                       description='Positive dips the middle; negative arches it upward. Ends stay fixed')
    peak_height: FloatProperty(name='Crown Peaks (tiles)',default=0,min=0,max=12,
                               description='Add broad peaks above the cliff shelf without lifting the shelf')
    peak_count: IntProperty(name='Peak Count',default=3,min=1,max=8)
    use_curve: BoolProperty(name='Use Source Curve',default=False,
                            description='Uses one open Bezier or Poly spline in world space; Alt+S changes width')
    source: PointerProperty(name='Source Curve',type=bpy.types.Object,
                            poll=lambda self,ob:ob.type=='CURVE')
    palette: EnumProperty(name='Preview Palette',items=[('MEADOW','Meadow / Warm Stone',''),
                         ('CAVERN','Cavern / Violet Rock',''),('ICE','Snow / Blue Rock','')],default='MEADOW')
    note: StringProperty(name='Critique',description='What works, what changed, and why; saved with the review bundle')
    category: EnumProperty(name='Correction Type',items=[(v,v.replace('_',' ').title(),'') for v in
                           ('topology_flow','subdivision','proportions','attachment','face_aspect',
                            'transition_construction','silhouette','other')],default='proportions')


def recipe(st):
    return {key:getattr(st,key) for key in PARAMS}


def mesh_snapshot(me):
    return {'vertices':[list(v.co) for v in me.vertices],
            'faces':[list(f.vertices) for f in me.polygons]}


def obj_text(snapshot,scale):
    lines=['# PS1 review: local coordinates, Z-up, raw units; no export resnap','o review_piece']
    lines+=['v '+' '.join(f'{x*scale:.9g}' for x in p) for p in snapshot['vertices']]
    lines+=['f '+' '.join(str(i+1) for i in f) for f in snapshot['faces']]
    return '\n'.join(lines)+'\n'


def export_review(context,ob,path):
    """A new directory holds baseline/current OBJs, metadata and a portable Blend."""
    if ob.mode=='EDIT': ob.update_from_editmode()
    root=Path(bpy.path.abspath(path))
    if root.exists():
        raise ValueError('Choose a new review folder name; existing reviews are never overwritten')
    baseline=json.loads(ob['ps1_baseline'])
    ev=ob.evaluated_get(context.evaluated_depsgraph_get())
    try:
        me=ev.to_mesh(preserve_all_data_layers=True,depsgraph=context.evaluated_depsgraph_get())
        current=mesh_snapshot(me)
    finally: ev.to_mesh_clear()
    scale=ob['ps1_piece_raw_per_unit']
    before=obj_text(baseline,scale)
    after=obj_text(current,scale)
    params=json.loads(ob['ps1_recipe'])
    workshop=bool(ob.get('ps1_piece_version'))
    metadata={'schema':'ps1-piece-review/1.0','addon_version':'.'.join(map(str,core().VERSION)),
      'operator':ob.get('ps1_op','ps1.piece_add (retired)' if workshop else 'unknown'),
      'sources':json.loads(ob.get('ps1_sources','[]')),
      'piece_id':ob['ps1_piece_id'],'name':ob.name,'recipe_at_creation':params,
      'pending_recipe':recipe(ob.ps1_piece) if workshop else params,'sampled_route':json.loads(ob['ps1_route']),
      'tile_scene_units':ob['ps1_piece_tile'],'raw_per_unit':scale,'axes':'Z_UP',
      'coordinate_space':'object_local; placement matrix is separate',
      'matrix_world':[list(row) for row in ob.matrix_world],
      'critique':ob.ps1_piece.note,'category':ob.ps1_piece.category,
      'status':'unreviewed_user_example','source_evidence':'derived_methods; not authentic level geometry',
      'baseline_ports':json.loads(ob['ps1_ports']),
      'ports_note':'Baseline indices only; topology edits can invalidate them. Inspect current vertex groups in blend.',
      'surface_roles':json.loads(ob.get('ps1_surface_roles','[]')),
      'surface_bands':['surface','crest','face','foot'] if 'ps1_band' in ob.data.attributes else [],
      'draft_metrics':geometry.audit(baseline['vertices'],baseline['faces']),
      'corrected_metrics':geometry.audit(current['vertices'],current['faces']),
      'draft_sha256':hashlib.sha256(before.encode()).hexdigest(),
      'corrected_sha256':hashlib.sha256(after.encode()).hexdigest(),
      'geometry_changed':before!=after,
      'limits':['No controller traversal or general self-intersection test',
                'OBJ stores geometry only; Blend retains UVs, corner Tint, materials and modifiers',
                'Creation snapshot precedes manual edits; rebuilt copies start a new baseline',
                'No automatic promotion into corpus measurements or generator rules']}
    if ob.get('ps1_workshop_edits'):
        metadata['mesh_workshop_edits'] = json.loads(ob['ps1_workshop_edits'])
        metadata['mesh_workshop_edits_note'] = ('Last 128 Workshop actions only, not a replay script. '
            'Native Blender edits are not logged; indices may be stale after topology changes.')
    if ob.get('ps1_plan_snapshot'):
        metadata['plan_build_at_creation'] = json.loads(ob['ps1_plan_snapshot'])
    preserved_objects = {ob}
    if ob.get('ps1_starter_kind') or ob.get('ps1_starter_root'):    # a starter assembly from an older file
        preserved_objects.update(ob.children_recursive)
    metadata['blend_objects'] = sorted(obj.name for obj in preserved_objects)
    metadata['geometry_comparison_scope'] = 'Selected mesh only; child objects in the Blend are preserved separately.'
    root.mkdir(parents=True,exist_ok=False)
    (root/'draft.obj').write_bytes(before.encode('utf8'))
    (root/'corrected.obj').write_bytes(after.encode('utf8'))
    (root/'review.json').write_text(json.dumps(metadata,indent=2)+'\n',encoding='utf8')
    bpy.data.libraries.write(str(root/'piece.blend'),preserved_objects,fake_user=True,path_remap='ABSOLUTE')
    (root/'README.txt').write_text('Append the object from piece.blend to inspect materials and edits.\n'
        'draft.obj and corrected.obj are local Z-up raw-unit geometry for teaching_store.py comparisons.\n'
        'review.json records critique, recipe, hashes, placement and limitations.\n'
        'This is an unreviewed example, not a corpus rule.\n',encoding='utf8')
    return metadata


class PS1_OT_piece_review(bpy.types.Operator,ExportHelper):
    """Save a new review directory with the generated draft, your edited version, the recipe,
your critique and a portable Blend. Works on any PS1 Level Tools output"""
    bl_idname='ps1.piece_review'
    bl_label='Export Correction Bundle'
    filename_ext='.ps1review'
    filter_glob: StringProperty(default='*.ps1review',options={'HIDDEN'})
    @classmethod
    def poll(cls,context):
        ob=context.object
        if ob is not None and ob.type=='MESH' and ob.get('ps1_baseline'):return True
        cls.poll_message_set('Select a mesh built by PS1 Level Tools (a baked or built piece; hand-made meshes have no '
                             'recorded draft to compare)')
        return False
    def execute(self,context):
        from . import identity
        identity.fix_copies()
        core()._to_object_mode(context)
        try: export_review(context,context.object,self.filepath)
        except (OSError,ValueError,RuntimeError) as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.report({'INFO'},'Saved draft, correction, recipe, critique and Blend to review directory')
        return {'FINISHED'}


CLASSES=(PS1_PieceSettings,PS1_OT_piece_review)


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)
    bpy.types.Object.ps1_piece=PointerProperty(type=PS1_PieceSettings)


def unregister():
    del bpy.types.Object.ps1_piece
    for cls in reversed(CLASSES): bpy.utils.unregister_class(cls)
