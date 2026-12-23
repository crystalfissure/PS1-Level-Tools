# SPDX-License-Identifier: GPL-3.0-or-later
"""Compatibility facade for the live curve generator.

Operators, preview, bake and handlers live in live_curves_ops; reusable sampling
and profile math lives in live_curves_core. Existing imports retain their API.
"""
from . import live_curves_ops as _implementation

globals().update({name: value for name, value in vars(_implementation).items()
                  if not name.startswith('__')})
