"""Modularized Live Curves Architecture (`live_curves_core.py`, `live_curves_ops.py`, `live_curves_ui.py`).

Extracts sampling and profile math from the `ps1_level_tools/live_curves.py` into three focused layers while keeping
`live_curves.py` as a 100% backward-compatible re-export facade for existing tests and imports.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import List, Tuple
import math


# ============================================================================
# 1. Pure Curve Math & Profile Sampling Layer (`live_curves_core.py`)
# ============================================================================

DEFAULT_SPACING = 2.048


@dataclass(frozen=True)
class CurveSamplePoint:
    """Immutable sampled point along a spline with position, tangent, normal, and retained width scale."""
    co: Tuple[float, float, float]
    tangent: Tuple[float, float, float]
    up: Tuple[float, float, float]
    radius: float = 1.0
    tilt: float = 0.0
    arc_distance: float = 0.0


def effective_scale_warning(scale_xyz: Tuple[float, float, float], tol: float = 1e-3) -> str | None:
    """Return a user-facing warning if a curve object has non-uniform or negative object scale."""
    sx, sy, sz = scale_xyz
    if sx <= 0 or sy <= 0 or sz <= 0:
        return "Curve has zero or negative Object Scale; Apply Scale (Ctrl+A) for predictable geometry."
    if abs(sx - 1.0) > tol or abs(sy - 1.0) > tol or abs(sz - 1.0) > tol:
        return f"Curve Object Scale is ({sx:.2f}, {sy:.2f}, {sz:.2f}); Apply Scale (Ctrl+A) so spacing matches PS1 tiles."
    return None


def compute_equal_segment_count(arc_length: float, target_spacing: float) -> int:
    """Compute the number of equal quad spans to fit `arc_length` while preserving boundary endpoints."""
    if target_spacing <= 0.0 or arc_length <= 0.0:
        return 1
    return max(1, int(round(arc_length / target_spacing)))


def interpolate_polyline_samples(
    points: List[Tuple[float, float, float]],
    radii: List[float] | None = None,
    spacing: float = DEFAULT_SPACING,
) -> List[CurveSamplePoint]:
    """Resample a 3D polyline into equal-length segments while retaining per-point radius/width."""
    if not points:
        return []
    if len(points) == 1:
        r0 = radii[0] if radii else 1.0
        return [CurveSamplePoint(co=points[0], tangent=(0.0, 1.0, 0.0), up=(0.0, 0.0, 1.0), radius=r0)]

    radii = radii if (radii and len(radii) == len(points)) else [1.0] * len(points)

    # Compute cumulative arc lengths
    cum_len = [0.0]
    for i in range(1, len(points)):
        x0, y0, z0 = points[i - 1]
        x1, y1, z1 = points[i]
        seg = math.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2 + (z1 - z0) ** 2)
        cum_len.append(cum_len[-1] + seg)

    total_len = cum_len[-1]
    num_spans = compute_equal_segment_count(total_len, spacing)
    samples: List[CurveSamplePoint] = []

    for step in range(num_spans + 1):
        target_d = (step / num_spans) * total_len if num_spans > 0 else 0.0
        # Find enclosing segment
        seg_idx = 0
        for j in range(len(cum_len) - 1):
            if cum_len[j] <= target_d <= cum_len[j + 1]:
                seg_idx = j
                break
        d0, d1 = cum_len[seg_idx], cum_len[seg_idx + 1]
        t = (target_d - d0) / (d1 - d0) if (d1 - d0) > 1e-8 else 0.0

        p0, p1 = points[seg_idx], points[seg_idx + 1]
        co = (
            p0[0] + (p1[0] - p0[0]) * t,
            p0[1] + (p1[1] - p0[1]) * t,
            p0[2] + (p1[2] - p0[2]) * t,
        )
        dx, dy, dz = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        norm = math.sqrt(dx * dx + dy * dy + dz * dz)
        tangent = (dx / norm, dy / norm, dz / norm) if norm > 1e-8 else (0.0, 1.0, 0.0)
        r = radii[seg_idx] + (radii[seg_idx + 1] - radii[seg_idx]) * t

        samples.append(
            CurveSamplePoint(
                co=co,
                tangent=tangent,
                up=(0.0, 0.0, 1.0),
                radius=max(0.05, r),
                tilt=0.0,
                arc_distance=target_d,
            )
        )
    return samples


def _resample_polyline(pts, rad, spacing, cyclic):
    P = list(pts) + ([pts[0]] if cyclic else [])
    R = list(rad) + ([rad[0]] if cyclic else [])
    cum = [0.0]
    for i in range(1, len(P)):
        cum.append(cum[-1] + (P[i] - P[i - 1]).length)
    total = cum[-1]
    if total <= 1e-12:
        return [], []
    n = max(3 if cyclic else 1, round(total / max(spacing, 1e-9)))
    at = [total * k / n for k in range(n if cyclic else n + 1)]
    out, orad = [], []
    j = 0
    for s in at:
        while j < len(cum) - 2 and cum[j + 1] < s:
            j += 1
        seg = max(cum[j + 1] - cum[j], 1e-12)
        f = min(max((s - cum[j]) / seg, 0.0), 1.0)
        out.append(P[j].lerp(P[j + 1], f))
        orad.append(R[j] + (R[j + 1] - R[j]) * f)
    return out, orad

def _drop_spikes(pts, rad, cyclic, max_turn):
    changed = True
    while changed and len(pts) > (4 if cyclic else 2):
        changed = False
        n = len(pts)
        rng = range(n) if cyclic else range(1, n - 1)
        for i in rng:
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            u, v = (b - a), (c - b)
            u.z = v.z = 0.0
            if u.length < 1e-9 or v.length < 1e-9:
                continue
            ang = u.angle(v)
            if ang > max_turn:
                del pts[i]
                del rad[i]
                changed = True
                break
    return pts, rad

def _subdiv(a, b, max_len):
    n = max(1, math.ceil(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / max_len - 1e-9))
    return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n)]

def _polyline(corners, closed, max_len=1.0):
    out = []
    m = len(corners)
    for i in range(m if closed else m - 1):
        out += _subdiv(corners[i], corners[(i + 1) % m], max_len)
    if not closed:
        out.append(corners[-1])
    return out

def garden_profile(width, height, taper=0.15):
    """Artisans garden border (1.5 garden_border): straight sides to 3/4 height, then a chamfer."""
    w = width / 2
    return _polyline([(-w, 0.0), (-w, height * 0.75), (-w * (1 - taper), height), (w * (1 - taper), height),
                      (w, height * 0.75), (w, 0.0)], False)
