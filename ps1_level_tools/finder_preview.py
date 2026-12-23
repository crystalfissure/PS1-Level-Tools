# SPDX-License-Identifier: GPL-3.0-or-later
"""Small geometry previews rendered in an isolated scene; never change the user's scene."""
import bpy
from mathutils import Vector


def bounds(context, objects):
    context.view_layer.update()
    graph=context.evaluated_depsgraph_get()
    points=[]
    for source in objects:
        if source.type not in {'MESH','CURVE','SURFACE','FONT'}:continue
        ob=source.evaluated_get(graph)
        # A curve carrying Geometry Nodes reports the guide's box, not the generated mesh: measure the mesh.
        mesh=ob.to_mesh() if source.type!='MESH' else None
        if mesh is not None and len(mesh.vertices):
            points+=[ob.matrix_world @ v.co for v in mesh.vertices]
        else:
            points+=[ob.matrix_world @ Vector(corner) for corner in ob.bound_box]
        if mesh is not None:ob.to_mesh_clear()
    if not points:raise ValueError('The selection has no mesh or curve geometry to save. Select the objects that make up '
                                   'the piece')
    lo=Vector(tuple(min(p[k] for p in points) for k in range(3)))
    hi=Vector(tuple(max(p[k] for p in points) for k in range(3)))
    return lo,hi


def render(context, objects, path, resolution=256, *, cutaway=False):
    """Snapshot evaluated geometry, fit a camera, render, and remove only our data."""
    lo,hi=bounds(context,objects)
    center=(lo+hi)/2
    graph=context.evaluated_depsgraph_get()
    scene=bpy.data.scenes.new('PS1 Finder Preview')
    made=[];data=[]
    try:
        for source in objects:
            if source.type not in {'MESH','CURVE','SURFACE','FONT'} or source.hide_render:continue
            evaluated=source.evaluated_get(graph)
            mesh=bpy.data.meshes.new_from_object(evaluated,depsgraph=graph)
            data.append(mesh)
            if cutaway:
                # Only the disposable preview mesh is cut. Keep the measured dimensions of the full room.
                import bmesh
                bm=bmesh.new()
                try:
                    bm.from_mesh(mesh)
                    threshold=lo.z+(hi.z-lo.z)*.48
                    hidden=[f for f in bm.faces if (source.matrix_world @ f.calc_center_median()).z>threshold]
                    bmesh.ops.delete(bm,geom=hidden,context='FACES')
                    bm.to_mesh(mesh)
                    mesh.update()
                finally:
                    bm.free()
            if not len(mesh.polygons) and source.type=='CURVE':
                curve=source.data.copy();data.append(curve)
                curve.bevel_depth=max((hi-lo).length*.004,.005);curve.bevel_resolution=0
                ob=bpy.data.objects.new('Outline preview',curve)
            else:ob=bpy.data.objects.new('Geometry preview',mesh)
            made.append(ob);scene.collection.objects.link(ob);ob.matrix_world=source.matrix_world.copy()
        camera_data=bpy.data.cameras.new('Finder preview camera');data.append(camera_data)
        camera=bpy.data.objects.new('Finder preview camera',camera_data);made.append(camera)
        scene.collection.objects.link(camera)
        direction=Vector((.45,-.75,2.5) if cutaway else (.8,-1,1.6)).normalized()
        extent=max((hi-lo).length,1)
        camera.location=center+direction*extent*2
        camera.rotation_euler=(center-camera.location).to_track_quat('-Z','Y').to_euler()
        camera_data.type='ORTHO';camera_data.ortho_scale=extent*1.15;camera_data.clip_end=extent*10+100
        scene.camera=camera
        scene.render.engine='BLENDER_WORKBENCH'
        scene.render.resolution_x=scene.render.resolution_y=resolution
        scene.render.resolution_percentage=100
        scene.render.image_settings.file_format='PNG';scene.render.film_transparent=False
        scene.render.filepath=str(path)
        scene.render.use_stamp=False
        shade=scene.display.shading
        shade.light='STUDIO';shade.color_type='MATERIAL';shade.show_shadows=True
        shade.show_cavity=True;shade.cavity_type='BOTH';shade.show_object_outline=True
        shade.background_type='VIEWPORT';shade.background_color=(1,1,1)   # matches the shipped previews
        scene.view_settings.view_transform='Standard'
        bpy.ops.render.render(write_still=True,scene=scene.name)
    finally:
        bpy.data.scenes.remove(scene)
        for ob in made:
            if ob.name in bpy.data.objects:bpy.data.objects.remove(ob,do_unlink=True)
        for block in data:
            pool=bpy.data.meshes if isinstance(block,bpy.types.Mesh) else bpy.data.curves if isinstance(block,bpy.types.Curve) else bpy.data.cameras
            if block.users==0:pool.remove(block)
    return [float(x) for x in hi-lo]
