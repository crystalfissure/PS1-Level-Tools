# Contributing to PS1 Level Tools

## Report a problem

Use the [bug report form](../../issues/new?template=bug_report.yml). Include the Blender version, the tool name and the selection you started with. For example, “In Edit Mode I selected four rim edges above a sloping bank, ran Stairs and set Rise to −2.” Describe what you expected, what happened and the exact warning, if any.

A small example is easiest to check. Make a copy before simplifying the scene. Remove unrelated objects, personal paths and materials you cannot share.

## Suggest a change

Open an issue first and describe the job you want the tool to do. If you send a pull request, keep it to one change and say what you tried in Blender to check it.

The extension is the `ps1_level_tools` folder:

| Area | Modules |
|---|---|
| Guides and Geometry Nodes | `live_*`, `spline_shapes.py`, `path_group.py` |
| Mesh selection and building | `edit_*`, `mesh_workshop.py`, `upper_levels.py` |
| Terrain and layouts | `ground.py`, `partition.py`, `rooms.py`, `planner.py` |
| Materials and vertex colours | `atlas_*`, `spyro_material.py`, `tint_kind.py` |
| Game scale and exchange | `core_settings.py`, `obj_io.py`, `export_check.py` |
| Finding and learning tools | `ui_panels.py`, `finder.py`, `ux_workshop_links.py` |

Use original work or material you have permission to share.

## Licence

The extension is licensed under [GPL-3.0-or-later](LICENSE). See [Data notes](ps1_level_tools/DATA_NOTES.txt) for the origin of the measured outlines.
