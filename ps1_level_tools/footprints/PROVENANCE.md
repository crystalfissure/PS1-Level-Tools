# Measured level outlines

The four outlines below are horizontal projections of native Near-region boundaries. Their `points`, `radius`, `area`, `source_region`, `source_stream`, and source hash are recorded in `footprints.json`.

| Outline | Native region | Boundary points | Measured area | Radius | Source height range |
|---|---:|---:|---:|---:|---:|
| Glimmer: region 53 | 53 | 23 | 132.580 | 11.536 | 1.760 |
| Glimmer: region 66 | 66 | 26 | 99.874 | 10.950 | 1.504 |
| Sunrise Spring: region 67 | 67 | 27 | 153.870 | 9.744 | 0.000 |
| Sunrise Spring: region 101 | 101 | 26 | 122.651 | 8.763 | 0.000 |

The Glimmer measurements use `Glimmer.sterrain` (SHA-256 `d0a16ece7c50d072f17129c54833ac69838138486a6071d18ac69d062373d9cd`). Sunrise Spring uses `Sunrise_Spring.sterrain` (SHA-256 `a8e3e70e142cceca9bfe9be31a4f44d85b43de87b2042d72691cd030c98ef27c`). Both were transformed to Blender-world source coordinates. Boundary edges were traced from each indexed source region, projected to the horizontal plane, then normalized around the polygon centroid by its maximum radius.

The region numbers identify source geometry, not named gameplay areas. These outlines preserve measured source silhouettes; they do not assert material type, walkability, or level-design intent. Existing Spyro 1 traces remain in the same catalog and predate this provenance record.

## Level areas

The twelve outlines in the Level areas group (keys starting `area_`) are not traced from any level. They are drawn
in `tools/build_footprint_shapes.py`: simple shapes of the kinds of area a 3D platformer hub or level is laid out
from, such as a bastion court, a cove round an inlet, a hub with portal alcoves or a switchback. Run that script
again to rebuild their points and previews after changing a shape.
