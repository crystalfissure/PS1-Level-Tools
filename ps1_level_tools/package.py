# SPDX-License-Identifier: GPL-3.0-or-later
"""`core()`: the add-on's package, looked up when called.

Modules reach the package's re-exported helpers through it (`core().tile_size(...)`), so a helper a test replaces on
the package (preferences, advanced_shown, gn_set, gn_draw, _new_generated_object) reaches every caller, and a module
can use a name from a module that imports it without an import cycle. One definition for every module."""
from pathlib import Path
import sys
import time
import tomllib


def core():
    """The package (ps1_level_tools, or bl_ext.<repo>.ps1_level_tools when installed as an extension)."""
    return sys.modules[__package__]


_next_version_check = 0.
_installed_version = ''


def build_versions():
    """An update on disk does not replace operators in an already open Blender."""
    global _next_version_check, _installed_version
    now = time.monotonic()
    if now >= _next_version_check:
        _next_version_check = now + 15.
        try:
            with Path(__file__).with_name('blender_manifest.toml').open('rb') as source:
                _installed_version = tomllib.load(source).get('version', '')
        except (OSError, ValueError):
            _installed_version = ''
    return '.'.join(map(str, core().VERSION)), _installed_version
