# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the script-built node groups between files and sessions.

The live tools build their node groups from Python. Blender updates the whole tree after every node, link and
setting a script adds, so the time grows with the square of the group's size: the Battlement (about 1,400 nodes)
takes several seconds, and every new file, and every test that starts a new file, paid it again.

A group is built once, written to a small .blend in the add-on's user folder, and appended from there the next
time a file needs it. Its folder is named by a hash of the add-on's code and the Blender version, so any change
to the code (a new VERSION, a fixed builder) or to Blender builds afresh. Only self-contained groups are kept: a group
that points at another data-block (a nested group, a material, an object) would bring a second copy of it along.
Any failure falls back to building the group from script, so the cache can never stop a tool working.
Installed as a legacy add-on (not an extension), and in the tests, the folder is in the system's temporary folder.

A release also ships its groups, built from its own code (tools/build_node_cache.py, a release step), in the add-on's
node_groups folder. They are used when nothing is in the user's cache yet and the add-on's Python files are exactly
the ones they were built from (manifest.json records their hash and the Blender version), so the first Live Room after
an update appears in a fraction of a second instead of after most of a minute. A newer Blender uses them as well: it
converts an older file's nodes as it loads them (compared node for node with groups built in Blender 5.3). A group that nests one other cached
group (the Cave holds its core) is kept with it, and the copy it brings is folded into the file's own (`inner`).
"""
import hashlib
import json
import os
import re
from pathlib import Path
import tempfile

import bpy

_KEY = None
_OWNER = '.ps1-node-cache-v1'
_OWNER_TEXT = 'PS1 Level Tools node cache v1\n'
_HASH = re.compile(r'[0-9a-f]{16}')
_ID = re.compile(r'[a-z][a-z0-9_]*_[0-9]+')
_CACHE_FILE = re.compile(r'[a-z][a-z0-9_]*_[0-9]+(?:\.[0-9]+\.tmp)?\.blend')


SHIPPED = Path(__file__).parent / 'node_groups'      # the release's own built groups (tools/build_node_cache.py)
MANIFEST = 'manifest.json'
_shipped_state = (None, False)


def code_hash(folder=None):
    """A hash of the add-on's Python files alone: what the shipped groups were built from. Readable without Blender
    (tools/release_plan.py checks a release's groups with it)."""
    h = hashlib.sha1()
    for path in sorted(Path(folder or Path(__file__).parent).glob('*.py')):
        h.update(path.name.encode())
        h.update(path.read_bytes())
    return h.hexdigest()[:16]


def _shipped_folder():
    """The shipped folder when its groups were built from this code in this Blender or an older one, else None."""
    global _shipped_state
    folder = SHIPPED
    if _shipped_state[0] != folder:
        usable = False
        try:
            manifest = json.loads((folder / MANIFEST).read_text(encoding='utf-8'))
            usable = (manifest.get('code') == code_hash()
                      and tuple(int(n) for n in manifest['blender'].split('.')) <= tuple(bpy.app.version[:2]))
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            pass
        _shipped_state = (folder, usable)
    return folder if _shipped_state[1] else None


def _shipped_path(cache_id):
    folder = _shipped_folder()
    if folder is None or not isinstance(cache_id, str) or not _ID.fullmatch(cache_id):
        return None
    path = folder / (cache_id + '.blend')
    return None if path.is_symlink() else path


def _code_key():
    global _KEY
    if _KEY is None:
        h = hashlib.sha1('{} {}'.format(bpy.app.version_string, getattr(bpy.app, 'build_hash', b'')).encode())
        for path in sorted(Path(__file__).parent.glob('*.py')):
            h.update(path.name.encode())
            h.update(path.read_bytes())
        _KEY = h.hexdigest()[:16]
    return _KEY


def _safe_directory(path):
    """Never follow a cache directory symlink or interpret a relative path as cwd."""
    return (path.is_absolute() and path != Path(path.anchor)
            and not any(p.is_symlink() for p in (path, *path.parents)))


def _owned(path):
    marker = path / _OWNER
    try:
        return (_safe_directory(path) and path.is_dir() and not marker.is_symlink()
                and marker.is_file() and marker.read_text() == _OWNER_TEXT)
    except (OSError, UnicodeError):
        return False


def _claim(path):
    if not _safe_directory(path):
        return False
    path.mkdir(parents=True, exist_ok=True)
    if _owned(path):
        return True
    # Old unmarked caches (or any other user content) are never adopted or cleaned.
    if any(path.iterdir()):
        return False
    with (path / _OWNER).open('x') as marker:
        marker.write(_OWNER_TEXT)
    return _owned(path)


def _folder():
    roots = []
    try:
        raw = bpy.utils.extension_path_user(__package__, path='node_groups', create=False)
        if isinstance(raw, str) and raw.strip() and Path(raw).is_absolute():
            roots.append(Path(raw))
    except Exception:
        pass
    # the system's temp root itself may sit under a link (macOS: /var is /private/var), so it is resolved first;
    # the cache folders below it are still never followed through a link
    try:
        roots.append(Path(tempfile.gettempdir()).resolve() / 'ps1_node_groups_v1')
    except (OSError, RuntimeError):
        pass
    key = _code_key()
    if not _HASH.fullmatch(key):
        return None
    for base in roots:
        try:
            if _claim(base) and _claim(base / key):
                return base / key
        except (OSError, ValueError):
            continue
    return None


def _path(cache_id):
    if not isinstance(cache_id, str) or not _ID.fullmatch(cache_id):
        return None
    folder = _folder()
    if folder is None:
        return None
    path = folder / (cache_id + '.blend')
    return None if path.is_symlink() else path


def self_contained(group, inner=None):
    """True when the group holds no pointer to another data-block (but `inner`, itself self-contained, if given)."""
    for node in group.nodes:
        tree = getattr(node, 'node_tree', None)
        if tree is not None and (inner is None or tree != inner or not self_contained(inner)):
            return False
        for sock in node.inputs:
            value = getattr(sock, 'default_value', None)
            if isinstance(value, bpy.types.ID):
                return False
    return True


def _load(path, accept=None, inner=None):
    """The group appended from one cache file, or None. With `inner`, the file holds the group and the one group it
    nests; the copy of that one is folded into `inner`, the file's own, and removed."""
    if path is None or not path.is_file():
        return None
    try:
        with bpy.data.libraries.load(str(path), link=False) as (source, target):
            if len(source.node_groups) != (1 if inner is None else 2):
                return None
            target.node_groups = list(source.node_groups)
        groups = [g for g in target.node_groups if g is not None]
    except Exception:
        return None
    if len(groups) != len(target.node_groups):
        for g in groups:
            bpy.data.node_groups.remove(g)
        return None
    if inner is None:
        group, copies = groups[0], []
    else:
        nested = {node.node_tree for g in groups for node in g.nodes if getattr(node, 'node_tree', None) is not None}
        outer = [g for g in groups if g not in nested]
        copies = [g for g in groups if g in nested]
        if len(outer) != 1 or len(copies) != 1:
            for g in groups:
                bpy.data.node_groups.remove(g)
            return None
        group = outer[0]
    if accept is not None and not accept(group):
        for g in groups:
            bpy.data.node_groups.remove(g)
        return None
    for copy in copies:
        if copy != inner:
            copy.user_remap(inner)
            bpy.data.node_groups.remove(copy)
    group.use_fake_user = False         # as a group just built: kept by the modifiers that use it
    return _unlinked(group)


def _own_roots():
    """The folders this add-on appends from: its own (live assets, the shipped groups) and its node-group caches."""
    roots = [Path(__file__).resolve().parent]
    try:
        raw = bpy.utils.extension_path_user(__package__, path='node_groups', create=False)
        if isinstance(raw, str) and raw.strip() and Path(raw).is_absolute():
            roots.append(Path(raw).resolve())
    except Exception:
        pass
    try:
        roots.append(Path(tempfile.gettempdir()).resolve() / 'ps1_node_groups_v1')
    except (OSError, RuntimeError):
        pass
    return roots


# The kinds of data the add-on appends, data before the objects and collections that use it: an object's copy then
# already uses its data's copy.
_APPENDED = ('node_groups', 'materials', 'images', 'textures', 'meshes', 'curves', 'objects', 'collections')


def snapshot():
    """Everything of the kinds the add-on appends, as it is now: pass it to unlink_appended after appending."""
    return {kind: set(getattr(bpy.data, kind)) for kind in _APPENDED}


def unlink_appended(before, also=()):
    """After appending: swap each item that came in since `before` (snapshot()) from one of this add-on's own files
    for a copy that keeps no link to that file, under the same name and with the same users. Appending records the
    source file's full path (the user's name in it) on every item, and Blender saves it in the .blend, so a level a
    user shares would carry it. Items from anywhere else (the user's own libraries) are left as they are, unless
    `also` names their file (a setpieces pack's, kept in the user's own folder). Python references to a swapped item
    no longer work: look new items up again by name. Returns how many were swapped."""
    roots = [*_own_roots(), *(Path(path).resolve() for path in also)]
    swapped = 0
    for kind in _APPENDED:
        data = getattr(bpy.data, kind)
        seen = before.get(kind, ())
        for block in [b for b in data if b not in seen]:
            weak = block.library_weak_reference
            if weak is None or block.library is not None:
                continue
            try:
                source = Path(bpy.path.abspath(weak.filepath)).resolve()
            except (OSError, RuntimeError, ValueError):
                continue
            if not any(source == root or root in source.parents for root in roots):
                continue
            name = block.name
            fresh = block.copy()
            block.user_remap(fresh)
            data.remove(block)
            fresh.name = name
            swapped += 1
    return swapped


def _unlinked(group):
    """`group` itself, or, when appending gave it a weak reference to the cache file it came from, a copy without one
    under the same name. Blender saves that reference (the cache file's full path, the user's name in it) in every
    .blend that uses the group, so a level shared with someone else would carry it; a copy keeps no such link."""
    if group.library_weak_reference is None:
        return group
    name = group.name
    fresh = group.copy()
    bpy.data.node_groups.remove(group)
    fresh.name = name
    return fresh


def fetch(cache_id, accept=None, inner=None):
    """The group appended from the user's cache, else from the release's shipped groups, or None."""
    try:
        group = _load(_path(cache_id), accept, inner)
        if group is None:
            group = _load(_shipped_path(cache_id), accept, inner)
        return group
    except Exception:
        return None


def store(cache_id, group, inner=None):
    """Write a freshly built group to the cache (with the one group it nests, `inner`). Never raises."""
    temporary = None
    try:
        path = _path(cache_id)
        if path is None or not self_contained(group, inner):
            return
        temporary = path.with_name('{}.{}.tmp.blend'.format(path.stem, os.getpid()))
        if temporary.is_symlink():
            temporary = None            # not ours: never written, never removed
            return
        bpy.data.libraries.write(str(temporary), {group}, path_remap='NONE', fake_user=True, compress=True)
        os.replace(temporary, path)
        temporary = None
        _tidy(path.parent.parent, path.parent.name)
    except Exception:
        # A write that failed part way leaves no half-written file behind in the cache folder.
        try:
            if temporary is not None and not temporary.is_symlink() and temporary.is_file():
                temporary.unlink()
        except OSError:
            pass


def _tidy(base, current):
    """Clean only explicitly owned versions containing nothing except cache files."""
    if not _owned(base) or not _HASH.fullmatch(current):
        return
    for folder in base.iterdir():
        if folder.name == current or not _HASH.fullmatch(folder.name) or not _owned(folder):
            continue
        try:
            items = list(folder.iterdir())
            # Unknown content makes the whole directory off limits, including its marker.
            if any(item.is_symlink() or not item.is_file()
                   or (item.name != _OWNER and not _CACHE_FILE.fullmatch(item.name)) for item in items):
                continue
            for item in items:
                if item.name != _OWNER:
                    item.unlink()
            (folder / _OWNER).unlink()
            folder.rmdir()
        except OSError:
            pass


NEUTRAL_INPUT = 'PS1 Neutral Tint'
ASSET_ATLAS_INPUT = 'PS1 Atlas Material'
ASSET_ATLAS_SWITCH = 'PS1 Use Shared Atlas'


def asset_atlas_output(group):
    """Append an optional single-material output; old modifiers default to their saved materials."""
    mat = group.interface.new_socket(ASSET_ATLAS_INPUT, in_out='INPUT', socket_type='NodeSocketMaterial')
    mat.hide_in_modifier = True
    switch = group.interface.new_socket(ASSET_ATLAS_SWITCH, in_out='INPUT', socket_type='NodeSocketBool')
    switch.default_value = False
    switch.hide_in_modifier = True
    inputs = group.nodes.new('NodeGroupInput')
    for output in [n for n in group.nodes if n.bl_idname == 'NodeGroupOutput']:
        target = output.inputs.get('Geometry')
        if target is None or not target.is_linked:
            continue
        link = target.links[0]
        source = link.from_socket
        group.links.remove(link)
        assign = group.nodes.new('GeometryNodeSetMaterial')
        group.links.new(source, assign.inputs['Geometry'])
        group.links.new(inputs.outputs[ASSET_ATLAS_INPUT], assign.inputs['Material'])
        choose = group.nodes.new('GeometryNodeSwitch')
        choose.input_type = 'GEOMETRY'
        group.links.new(inputs.outputs[ASSET_ATLAS_SWITCH], choose.inputs['Switch'])
        group.links.new(source, choose.inputs['False'])
        group.links.new(assign.outputs['Geometry'], choose.inputs['True'])
        group.links.new(choose.outputs['Output'], target)
    group['ps1_asset_atlas_output'] = True


def uv_map_first(group, uv='UVMap'):
    """Put a library group's UVMap before the other UV maps it stores (a flow map that scrolls water or lava), so the
    first UV map an FBX export writes, Unreal's UV channel 0, is the tile map. Geometry Nodes keeps attributes in the
    order they were made, so each other FLOAT2 corner map is captured, removed and stored again at the output, after
    UVMap. A publish step (tools/build_live_node_assets.py, build_molten_node_assets.py). Returns the names moved."""
    names = sorted({n.inputs['Name'].default_value for n in group.nodes
                    if n.bl_idname == 'GeometryNodeStoreNamedAttribute' and n.data_type == 'FLOAT2'
                    and n.domain == 'CORNER' and not n.inputs['Name'].is_linked}
                   - {'', uv})
    if not names:
        return []
    for output in [n for n in group.nodes if n.bl_idname == 'NodeGroupOutput']:
        target = output.inputs.get('Geometry')
        if target is None or not target.is_linked:
            continue
        link = target.links[0]
        geometry = link.from_socket
        group.links.remove(link)
        for name in names:
            read = group.nodes.new('GeometryNodeInputNamedAttribute')
            read.data_type = 'FLOAT_VECTOR'
            read.inputs['Name'].default_value = name
            capture = group.nodes.new('GeometryNodeCaptureAttribute')
            capture.domain = 'CORNER'
            capture.capture_items.clear()          # 5.2 starts a new node with a Selection item of its own
            capture.capture_items.new('VECTOR', name)
            group.links.new(geometry, capture.inputs['Geometry'])
            group.links.new(read.outputs['Attribute'], capture.inputs[name])
            remove = group.nodes.new('GeometryNodeRemoveAttribute')
            remove.inputs['Name'].default_value = name
            group.links.new(capture.outputs['Geometry'], remove.inputs['Geometry'])
            store = group.nodes.new('GeometryNodeStoreNamedAttribute')
            store.data_type = 'FLOAT2'
            store.domain = 'CORNER'
            store.inputs['Name'].default_value = name
            group.links.new(remove.outputs['Geometry'], store.inputs['Geometry'])
            group.links.new(capture.outputs[name], store.inputs['Value'])
            geometry = store.outputs['Geometry']
        group.links.new(geometry, target)
    group['ps1_uv_map_first'] = names
    return names


def use_asset_atlas(mod, material, bind=True):
    """Opt a newly added asset into one material, keeping all original socket values intact. `bind`: put the atlas
    tiles stage on its group too (atlas_tiles.bind), as in a level; the library builders (tools/build_*_node_assets.py)
    pass False, so a shipped group never carries the stage or a scene's settings group."""
    from . import _iface_identifier, gn_set
    group = mod.node_group
    if group is None or not group.get('ps1_asset_atlas_output'):
        return False
    gn_set(mod, _iface_identifier(group, ASSET_ATLAS_INPUT), material)
    gn_set(mod, _iface_identifier(group, ASSET_ATLAS_SWITCH), True)
    if bind:
        from . import atlas_tiles
        atlas_tiles.bind(mod)           # one atlas tile per face, as a bake gives
    return True


def neutral_tint_output(group):
    """Append a neutral Tint store to a newly built group, preserving earlier socket IDs."""
    socket = group.interface.new_socket(NEUTRAL_INPUT, in_out='INPUT', socket_type='NodeSocketColor')
    socket.default_value = (0.5, 0.5, 0.5, 1.0)
    socket.hide_in_modifier = True
    for item in group.interface.items_tree:
        if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.name in {
                'Tint', 'Tint Scale', 'Tint Name', 'Shade Sides', 'Shade Underside'}:
            item.hide_in_modifier = True
    inputs = group.nodes.new('NodeGroupInput')
    for output in [n for n in group.nodes if n.bl_idname == 'NodeGroupOutput']:
        target = output.inputs.get('Geometry')
        if target is None or not target.is_linked:
            continue
        link = target.links[0]
        source = link.from_socket
        group.links.remove(link)
        store = group.nodes.new('GeometryNodeStoreNamedAttribute')
        store.data_type = 'FLOAT_COLOR'
        store.domain = 'CORNER'
        store.inputs['Name'].default_value = 'Tint'
        if inputs.outputs.get('Tint Name') is not None:
            named = group.nodes.new('GeometryNodeStoreNamedAttribute')
            named.data_type = 'FLOAT_COLOR'
            named.domain = 'CORNER'
            group.links.new(source, named.inputs['Geometry'])
            group.links.new(inputs.outputs['Tint Name'], named.inputs['Name'])
            group.links.new(inputs.outputs[NEUTRAL_INPUT], named.inputs['Value'])
            source = named.outputs['Geometry']
        group.links.new(source, store.inputs['Geometry'])
        group.links.new(inputs.outputs[NEUTRAL_INPUT], store.inputs['Value'])
        group.links.new(store.outputs['Geometry'], target)
    group['ps1_neutral_tint_output'] = True


def reusable_output(group, inner_marker=None):
    """Cheap check for a local generator suitable for a new modifier.

    Leave the user's old piece as it stands. In particular, a same-version marker
    can also be present on a disconnected tree or a backup kept during refresh.
    """
    from . import atlas_tiles, live_refresh
    if (not group or group.library or group.bl_idname != 'GeometryNodeTree'
            or group.get(live_refresh.KEPT) or group.get(live_refresh.DECLINED)):
        return False
    output = group.nodes.get('Group Output')
    if not output or output.type != 'GROUP_OUTPUT' or not output.is_active_output:
        output = next((n for n in group.nodes if n.type == 'GROUP_OUTPUT' and n.is_active_output), None)
    if not output:
        return False
    socket = next((s for s in output.inputs if s.type == 'GEOMETRY'), None)
    if socket is None or not socket.is_linked:
        return False
    # A disconnected input on the atlas stage also leaves a connected but empty output.
    edge = next(iter(socket.links), None)
    if edge is None or not edge.is_valid or edge.is_muted:
        return False
    source = edge.from_node
    if atlas_tiles.is_stage(source):
        if not any(link.is_valid and not link.is_muted for link in source.inputs[0].links):
            return False
    if inner_marker:
        children = {n.node_tree for n in group.nodes if n.type == 'GROUP'
                    and n.node_tree and n.node_tree.get(inner_marker) is not None}
        if not children or not all(reusable_output(child) for child in children):
            return False
    return True


def current(marker, version, name, build, cache_id):
    """The group this version of a script-built kind makes: the file's own (marked `marker` = `version`, not linked
    from a library), else one from the cache or built now (built). Every make_group() of a live piece goes here."""
    for group in bpy.data.node_groups:
        if group.get(marker) == version and reusable_output(group):
            return group
    return built(name, build, cache_id)


def built(name, build, cache_id, accept=None, inner=None):
    """A new node group called name, made by build(group) or appended from the cache. `inner`: the one cached group
    it nests (the file's own copy; the cached copy is folded into it)."""
    from . import live_refresh
    group = fetch(cache_id, accept, inner)
    if group is not None:
        # Record the baseline before the first hand edit, even on a cache hit.
        live_refresh.stamp(group)
        return group
    group = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    try:
        build(group)
        if cache_id.startswith(('fence_', 'stairs_', 'battlement_', 'bridge_', 'tunnel_',
                                'drop_cave_', 'revolve_', 'prop_', 'room_')):
            neutral_tint_output(group)
    except Exception:
        bpy.data.node_groups.remove(group)      # never leave a half-built group behind
        raise
    store(cache_id, group, inner)
    live_refresh.stamp(group)
    return group
