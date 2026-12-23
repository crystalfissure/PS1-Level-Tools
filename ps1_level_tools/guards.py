"""Small guards used across the add-on (first written as the review's bug fixes).

* `safe_grid_dimensions`: keeps Build Ground's fill spacing (`ground.fill_domain`) finite and above zero, and the
  grid at most 256 x 256; the size limit itself is area-based in `ground.py`, so long thin grounds still build.
* `safe_foreach_material_index`: sets every face's material index, skipping a mesh with no faces.
* `safe_del_rna_prop`: removes a registered RNA property only if it is there, so `unregister()` survives an
  extension reload after a partial registration.
"""

from __future__ import annotations
import math
from typing import Tuple

MIN_GRID_FRACTION = 1.0 / 16.0  # the smallest spacing, as a fraction of the tile
MAX_GRID_SPAN = 256    # Caps single grid generation at 256x256 (65,536 quads) to prevent UI lockups


def safe_grid_dimensions(
    size_x: float,
    size_y: float,
    grid_size: float = 2.048,
    tile: float = 2.048,
) -> Tuple[int, int, float]:
    """Clamp `grid_size` and compute bounded `(cols, rows, safe_grid_size)` for `ground.build_ground_grid`.

    The floor is 1/16 of `tile`, so a small custom tile (Level Units allows any) keeps the spacing asked for; at
    the 2.048 tile it is 0.128, as before. A tile that is not finite and positive falls back to 2.048."""
    tile = float(tile) if tile is not None else 2.048
    if not (math.isfinite(tile) and tile > 0.0):
        tile = 2.048
    gs = float(grid_size) if grid_size is not None else tile
    safe_gs = max(tile * MIN_GRID_FRACTION, gs) if math.isfinite(gs) else tile
    sx, sy = abs(float(size_x)), abs(float(size_y))
    if not math.isfinite(sx) or not math.isfinite(sy):
        raise ValueError('Ground dimensions must be finite')
    sx, sy = max(safe_gs, sx), max(safe_gs, sy)
    cols = min(MAX_GRID_SPAN, max(1, int(round(sx / safe_gs))))
    rows = min(MAX_GRID_SPAN, max(1, int(round(sy / safe_gs))))
    return cols, rows, safe_gs


def safe_foreach_material_index(mesh, mat_index: int = 0) -> int:
    """Safely assign `mat_index` to all polygons on `mesh`, skipping zero-polygon meshes."""
    poly_count = len(getattr(mesh, "polygons", ()))
    if poly_count > 0:
        mesh.polygons.foreach_set("material_index", [int(mat_index)] * poly_count)
    return poly_count


def safe_del_rna_prop(rna_type, prop_name: str) -> bool:
    """Delete a dynamic RNA property only if currently registered on `rna_type`."""
    if hasattr(rna_type, prop_name):
        delattr(rna_type, prop_name)
        return True
    return False
