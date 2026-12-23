# SPDX-License-Identifier: GPL-3.0-or-later
"""Setpieces packs for Find & Create: separate downloads of ready pieces, kept in one folder of the user's own.

A pack is a folder with a finder.json (the manifest finder_catalog.manifest_entries reads), Blends and thumbnails;
tools/build_piece_pack.py makes one. It arrives as a ZIP. Add Setpieces unpacks the ZIP into the packs folder. A ZIP
or an unpacked pack put there by hand is picked up when Find & Create opens or is refreshed.

A pack is data from somewhere else: only its Blends, pictures and text are unpacked, never code, and nothing in it
can name a file outside its own folder.
"""
import json
import re
import shutil
import time
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath

import bpy
from bpy.props import StringProperty

from . import finder_catalog as catalog
from .package import core

MANIFEST = 'finder.json'
FOLDER = 'PS1 Level Tools Setpieces'
SUFFIXES = {'.blend', '.png', '.webp', '.json', '.txt'}
MAX_FILES = 20000
MAX_BYTES = 4 * 1024 ** 3
NO_PIECES = 'has no setpieces in it. Choose the setpieces download, or a folder it was unpacked to'


def folder(context):
    prefs = core().preferences(context)
    chosen = context.window_manager.ps1_finder.packs_override or (getattr(prefs, 'finder_packs_dir', '') if prefs else '')
    return Path(bpy.path.abspath(chosen or str(Path(bpy.utils.user_resource('DATAFILES')) / FOLDER))).resolve()


def describe(text):
    """The pack a manifest belongs to, as {id, name, version, atlas, pieces}; ValueError when it is not one."""
    data = json.loads(text)
    pack = data.get('pack') if isinstance(data, dict) else None
    if not isinstance(pack, dict) or not pack.get('id') or not isinstance(data.get('pieces'), list):
        raise ValueError('not a setpieces pack')
    if data.get('schema') != 1:
        raise ValueError('this pack was made for a newer PS1 Level Tools')
    return dict(id=str(pack['id']), name=str(pack.get('name') or pack['id']), version=str(pack.get('version', '')),
                atlas=str(pack.get('atlas') or ''), pieces=len(data['pieces']))


def _manifests(root):
    """finder.json in a folder, its folders and theirs: unpacking a ZIP often adds a folder of the ZIP's name."""
    level = [Path(root)]
    for _depth in range(3):
        inner = []
        for place in level:
            if (place / MANIFEST).is_file():
                yield place / MANIFEST
                if _depth:              # below the packs folder itself, a pack holds no other pack
                    continue
            try:
                inner += sorted(p for p in place.iterdir() if p.is_dir() and not p.name.startswith('.'))
            except OSError:
                continue
        level = inner


_installed = [None, ([], [])]


def installed(root):
    """Every pack in the packs folder, one of each id (the newest version), and what is wrong with the others. Read
    from disk again only when the folder changed. Do not change what this returns."""
    key = signature(root)
    if _installed[0] != key:
        _installed[:] = [key, _read_installed(root)]
    return _installed[1]


def _read_installed(root):
    packs, errors = {}, []
    for manifest in _manifests(root):
        try:
            pack = describe(manifest.read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            errors.append(f'{manifest.parent.name}: {error}')
            continue
        pack['folder'] = manifest.parent
        other = packs.get(pack['id'])
        if other is None or _order(pack) > _order(other):
            packs[pack['id']] = pack
    return list(packs.values()), errors


def _order(pack):
    return [int(n) for n in re.findall(r'\d+', pack['version'])]


_signature = [None, -10., None]        # the folder, when it was last looked at, what was in it


def signature(root):
    """Changes when a pack or ZIP is put in the packs folder or taken out. The panel asks on every redraw, so the disk
    is looked at once a second at most."""
    now = time.monotonic()
    if _signature[0] != str(root) or now - _signature[1] > 1.:
        found = []
        try:
            for path in sorted(Path(root).iterdir()):
                if not path.name.startswith('.'):
                    found.append((path.name, path.stat().st_mtime_ns, path.stat().st_size))
            found += [(str(m), m.stat().st_mtime_ns) for m in _manifests(root)]
        except OSError:
            pass
        _signature[:] = [str(root), now, (str(root), *found)]
    return _signature[2]


def look_again():
    _signature[1] = -10.


def _pack_in_zip(archive):
    """(the pack, its folder inside the ZIP), or None."""
    names = sorted((n for n in archive.namelist() if PurePosixPath(n).name == MANIFEST), key=lambda n: n.count('/'))
    for name in names[:5]:
        if archive.getinfo(name).file_size > 64 * 1024 ** 2:
            continue
        try:
            return describe(archive.read(name).decode('utf-8')), name[:-len(MANIFEST)]
        except (ValueError, KeyError):
            continue
    return None


_zips = {}
_waiting = [None, []]


def waiting(root):
    """ZIPs in the packs folder whose pack is not unpacked there yet (or is an older version)."""
    key = signature(root)
    if _waiting[0] != key:
        _waiting[:] = [key, _read_waiting(root)]
    return _waiting[1]


def _read_waiting(root):
    have = {p['id']: p for p in installed(root)[0]}
    result = []
    try:
        paths = sorted(p for p in Path(root).iterdir() if p.suffix.lower() == '.zip')
    except OSError:
        return result
    for path in paths:
        try:
            key = (str(path), path.stat().st_mtime_ns, path.stat().st_size)
            if key not in _zips:
                with zipfile.ZipFile(path) as archive:
                    found = _pack_in_zip(archive)
                _zips[key] = found and found[0]
        except (OSError, zipfile.BadZipFile):
            continue                    # still being copied, or not a ZIP
        pack = _zips[key]
        if pack and (pack['id'] not in have or _order(pack) > _order(have[pack['id']])):
            result.append(path)
    return result


def _unpack(source, target):
    """Copy the pack in a ZIP or a folder to a new folder. Only its own data files, only below the target."""
    target.mkdir(parents=True)
    if source.is_dir():
        files = [(p.relative_to(source).as_posix(), p) for p in sorted(source.rglob('*')) if p.is_file()]
        if len(files) > MAX_FILES or sum(p.stat().st_size for _n, p in files) > MAX_BYTES:
            raise ValueError('That folder holds far more than a setpieces pack')
        for name, path in files:
            if path.suffix.lower() in SUFFIXES:
                out = catalog.inside(target, name)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, out)
        return
    with zipfile.ZipFile(source) as archive:
        found = _pack_in_zip(archive)
        if found is None:
            raise ValueError(f'{source.name} {NO_PIECES}')
        prefix = found[1]
        members = [m for m in archive.infolist() if not m.is_dir() and m.filename.startswith(prefix)
                   and PurePosixPath(m.filename).suffix.lower() in SUFFIXES]
        if len(members) > MAX_FILES or sum(m.file_size for m in members) > MAX_BYTES:
            raise ValueError(f'{source.name} holds far more than a setpieces pack')
        for member in members:
            try:
                out = catalog.inside(target, member.filename[len(prefix):])
            except ValueError:
                raise ValueError(f'{source.name} was refused: it holds a file outside its own folder') from None
            out.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as read, open(out, 'wb') as write:
                shutil.copyfileobj(read, write, 1 << 20)


def install(root, source):
    """Put the pack in `source` (a ZIP, a pack folder, or its finder.json) in the packs folder, over an older copy of
    itself. The copy there stays as it was unless the new one is complete. Returns the pack."""
    root, source = Path(root), Path(source)
    if source.name == MANIFEST:
        source = source.parent
    if source.is_dir():
        manifest = next(_manifests(source), None)
        if manifest is None:
            raise ValueError(f'{source.name} {NO_PIECES}')
        source = manifest.parent
        if root == source or root in source.parents:        # it is there already
            return dict(describe(manifest.read_text(encoding='utf-8')), folder=source)
    elif not source.is_file():
        raise ValueError(f'{source.name or "The file"} is not there any more')
    elif not zipfile.is_zipfile(source):
        raise ValueError(f'{source.name} is not a ZIP, or its download did not finish')
    root.mkdir(parents=True, exist_ok=True)
    fresh, old = root / f'.new-{uuid.uuid4().hex[:8]}', root / f'.old-{uuid.uuid4().hex[:8]}'
    try:
        _unpack(source, fresh)
        text = (fresh / MANIFEST).read_text(encoding='utf-8')
        pack = describe(text)
        lost = {e['blend'] for e in json.loads(text)['pieces'] if not catalog.inside(fresh, e['blend']).is_file()}
        if lost:
            raise ValueError(f"{source.name} is incomplete: {sorted(lost)[0]} is missing. Download it again")
        before = next((p for p in installed(root)[0] if p['id'] == pack['id']), None)
        if before and before['folder'] != root:
            place = before['folder']
        else:
            name = re.sub(r'[^\w .()-]+', '', pack['name']).strip(' .') or 'Setpieces'
            place = root / name
            for n in range(2, 100):
                if not place.exists():
                    break
                place = root / f'{name} {n}'
        try:
            if place.exists():
                place.rename(old)
            fresh.rename(place)
        except OSError as error:
            if old.exists() and not place.exists():
                old.rename(place)
            raise ValueError(f'{place.name} is in use, so it could not be replaced. Close any window showing its '
                             'folder and try again') from error
    except (zipfile.BadZipFile, EOFError, RuntimeError, zlib.error) as error:
        raise ValueError(f'{source.name} could not be read. Download it again ({error})') from error
    finally:
        for leftover in (fresh, old):
            shutil.rmtree(leftover, ignore_errors=True)
        look_again()
    return dict(pack, folder=place)


def entries(root):
    """Every piece of every pack, for the gallery, and what could not be read."""
    result = []
    packs, errors = installed(root)
    for pack in packs:
        try:
            result += catalog.manifest_entries(pack['folder'], pack)
        except (OSError, ValueError, KeyError, TypeError) as error:
            errors.append(f"{pack['name']}: {error}")
    return result, errors


def register_library(context):
    """List each pack in Blender's Asset Browser too, and forget the ones whose folder is gone."""
    root = folder(context)
    libraries = context.preferences.filepaths.asset_libraries
    packs = installed(root)[0]
    here = {pack['folder']: pack['name'] for pack in packs}
    for library in list(libraries):
        path = Path(bpy.path.abspath(library.path)) if library.path else None
        if path is None:
            continue
        if path in here:
            del here[path]
        elif root in path.parents and not path.exists():
            libraries.remove(library)
    for path, name in here.items():
        library = libraries.new(name=name, directory=str(path))
        library.import_method = 'APPEND'


def mark(pack):
    return f"{pack['id']} {pack['version']}"


def unseen(context):
    """Packs unpacked into the folder by hand that Find & Create has not shown yet, for a hint in the panel."""
    from . import finder
    known = finder.index(context).get('packs', [])
    return [p for p in installed(folder(context))[0] if mark(p) not in known]


def arrive(context):
    """Unpack the ZIPs put in the packs folder and show a pack that is new. Returns the new packs and what went wrong."""
    from . import finder, finder_library
    root = folder(context)
    look_again()
    notes = []
    for path in waiting(root):
        try:
            install(root, path)
        except (OSError, ValueError) as error:
            notes.append(str(error))
    packs = installed(root)[0]
    personal = finder.paths(context)[0]
    index = finder_library.read_index(personal)
    known = index.get('packs', [])
    marks = [mark(p) for p in packs]
    new = [p for p in packs if mark(p) not in known]
    if marks != known:                  # what was there last time, so a pack put back later counts as new again
        index['packs'] = marks
        finder_library.write_index(personal, index)
        register_library(context)
    if new:
        show(context, new[0])
    return new, notes


def show(context, pack):
    """Open the gallery on a pack's first piece."""
    from . import finder
    finder.invalidate()
    state = context.window_manager.ps1_finder
    state.query = state.level = state.tags = ''
    state.purpose = state.size = 'ALL'
    state.favorites_only = state.recent_only = False
    state.kind = 'STATIC'
    first = next((e['id'] for e in finder.entries(context) if e.get('pack') == pack['id']), None)
    if first:
        state.choice = first


def summary(pack):
    return f"{pack['name']}{' ' + pack['version'] if pack['version'] else ''}: {pack['pieces']} pieces"


class PS1_OT_finder_pack_add(bpy.types.Operator):
    """Add a setpieces download to Find & Create. Choose the ZIP as it was downloaded. Adding a newer version replaces
the old one; pieces already in your levels stay as they are"""
    bl_idname = 'ps1.finder_pack_add'
    bl_label = 'Add Setpieces'
    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    filter_glob: StringProperty(default='*.zip;' + MANIFEST, options={'HIDDEN'})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if not self.filepath:
            self.report({'WARNING'}, 'Choose the setpieces ZIP you downloaded')
            return {'CANCELLED'}
        try:
            pack = install(folder(context), bpy.path.abspath(self.filepath))
            arrive(context)
            show(context, pack)
        except (OSError, ValueError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, f'{summary(pack)}. They are under Setpieces in Find & Create')
        return {'FINISHED'}


class PS1_OT_finder_pack_folder(bpy.types.Operator):
    """Open the folder setpieces are kept in. Put a setpieces ZIP or its folder here, then refresh Find & Create. To
remove a set, delete its folder"""
    bl_idname = 'ps1.finder_pack_folder'
    bl_label = 'Open Setpieces Folder'

    def execute(self, context):
        root = folder(context)
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.report({'ERROR'}, f'The folder could not be made: {error}')
            return {'CANCELLED'}
        if not bpy.app.background:
            bpy.ops.wm.path_open(filepath=str(root))
        return {'FINISHED'}


class PS1_OT_finder_pack_atlas(bpy.types.Operator):
    """Use the atlas that came with the setpieces as this scene's Atlas Material, so the pieces you build show its
grass, rock and paving too"""
    bl_idname = 'ps1.finder_pack_atlas'
    bl_label = 'Use Its Atlas in This Scene'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from . import finder, finder_library
        entry = finder.current(context)
        material = finder_library.pack_material(context, entry) if entry else None
        if material is None:
            self.report({'WARNING'}, 'Choose a setpiece that came with an atlas first')
            return {'CANCELLED'}
        context.scene.ps1_settings.atlas_material = material
        self.report({'INFO'}, f'Atlas Material is now {material.name}. Clear it under Atlas & Tint to go back to grey')
        return {'FINISHED'}


def draw_invitation(layout):
    """No pack yet: say what it is and how to add one."""
    from .planner import _wrapped_labels
    box = layout.box()
    _wrapped_labels(box, 'Ready-made setpieces are a separate download. Add the ZIP here and they join the gallery.')
    draw_buttons(box)


def draw_buttons(layout):
    row = layout.row(align=True)
    row.operator('ps1.finder_pack_add', text='Add Setpieces', icon='IMPORT')
    row.operator('ps1.finder_pack_folder', text='', icon='FILE_FOLDER')


classes = (PS1_OT_finder_pack_add, PS1_OT_finder_pack_folder, PS1_OT_finder_pack_atlas)
