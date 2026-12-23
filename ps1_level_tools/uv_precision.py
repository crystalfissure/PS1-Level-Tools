# SPDX-License-Identifier: GPL-3.0-or-later
"""Estimate UV0 drift in the UE 4.27 static mesh build without touching the source."""
import numpy as np
from bpy.props import IntProperty


def texture_side():
    return IntProperty(name='Texture Side (px)', default=1024, min=1, max=32768,
                       description='Reference side of a square texture in pixels. For a rectangular image use the '
                                   'longer side for a conservative check. Flag UV0 shifts of at least one pixel')


def uv_shifts(layer):
    """Max shift along U or V at each corner. Return infinity for invalid UVs.

    Blender FBX and Unreal use opposite V directions. UE 4.27 truncates
    normal values to a ten-bit fraction, unlike a nearest float16 conversion.
    Work on a copy and leave the active and render layers alone.
    """
    uv = np.empty(len(layer.uv) * 2, dtype=np.float32)
    if not uv.size:
        return uv
    # The attribute values: the same floats as layer.data's 'uv', read about 50 times faster.
    layer.uv.foreach_get('vector', uv)
    uv[1::2] = 1. - uv[1::2]
    magnitude = np.abs(uv)
    invalid = ~np.isfinite(magnitude)
    magnitude[invalid] = 0.
    _, exponent = np.frexp(magnitude)
    step = np.ldexp(np.float32(1.), np.maximum(-24, exponent - 11))
    scaled = magnitude / step
    # Normal values round down in magnitude. Subnormals use the nearest step.
    mantissa = np.where(exponent < -13, np.floor(scaled + .5), np.floor(scaled))
    packed = np.minimum(mantissa * step, 65504.)
    delta = np.abs(magnitude - packed)
    delta[invalid] = np.inf
    return np.maximum(delta[::2], delta[1::2])


def risk_faces(mesh, pixels):
    if not mesh.uv_layers or not mesh.polygons:
        return set()
    delta = uv_shifts(mesh.uv_layers[0])
    starts = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get('loop_start', starts)
    peak = np.maximum.reduceat(delta, starts)
    return set(np.flatnonzero(peak * pixels >= 1.).tolist())
