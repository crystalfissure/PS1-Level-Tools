"""A game controller for Play Test, read through Windows' XInput (Blender itself sees no gamepads).

Any controller Windows offers as an Xbox controller works: an Xbox pad, or a PlayStation or Switch pad through Steam
Input or DS4Windows. Elsewhere, or with no controller plugged in, `read()` gives None and Play Test stays on the keys.

The buttons follow Blowhard's Revenge's DefaultInput.ini: Jump on the bottom face button (A /
Cross), Charge on the left one (X / Square), Hover on the top one (Y / Triangle), MoveForward and MoveRight on the
left stick, TurnRate and LookUpRate on the right stick, TurnRate_Remappable on the triggers (left turns one way, right
the other). Back goes to the start and Start stops, as R and Esc do.
"""
import ctypes
import math
import sys

# XInput's button bits
BUTTONS = {'DPAD_UP': 0x0001, 'DPAD_DOWN': 0x0002, 'DPAD_LEFT': 0x0004, 'DPAD_RIGHT': 0x0008, 'START': 0x0010,
           'BACK': 0x0020, 'LEFT_THUMB': 0x0040, 'RIGHT_THUMB': 0x0080, 'LEFT_SHOULDER': 0x0100,
           'RIGHT_SHOULDER': 0x0200, 'A': 0x1000, 'B': 0x2000, 'X': 0x4000, 'Y': 0x8000}
DEAD = 0.25           # Unreal 4.27's default dead zone for the gamepad sticks (radial here, then rescaled)
TRIGGER_DEAD = 30 / 255.0


class _Pad(ctypes.Structure):
    _fields_ = [('wButtons', ctypes.c_ushort), ('bLeftTrigger', ctypes.c_ubyte), ('bRightTrigger', ctypes.c_ubyte),
                ('sThumbLX', ctypes.c_short), ('sThumbLY', ctypes.c_short),
                ('sThumbRX', ctypes.c_short), ('sThumbRY', ctypes.c_short)]


class _State(ctypes.Structure):
    _fields_ = [('dwPacketNumber', ctypes.c_uint), ('Gamepad', _Pad)]


class Pad:
    """One reading: `move` and `look` are (x, y) in -1..1 past the dead zone (y up), `buttons` the names held,
    `turn` the triggers' turn (right trigger positive)."""

    def __init__(self, move=(0.0, 0.0), look=(0.0, 0.0), buttons=(), turn=0.0):
        self.move, self.look, self.buttons, self.turn = tuple(move), tuple(look), frozenset(buttons), float(turn)


def stick(x, y, dead=DEAD):
    """Raw axes (-1..1) to a stick past a radial dead zone, rescaled so it starts from 0 and reaches 1."""
    m = math.hypot(x, y)
    if m <= dead:
        return 0.0, 0.0
    k = min(1.0, (m - dead) / (1.0 - dead)) / m
    return x * k, y * k


def trigger(v):
    return 0.0 if v <= TRIGGER_DEAD else (v - TRIGGER_DEAD) / (1.0 - TRIGGER_DEAD)


_DLL = None
_TRIED = False


def _dll():
    global _DLL, _TRIED
    if not _TRIED:
        _TRIED = True
        if sys.platform == 'win32':
            for name in ('xinput1_4', 'xinput1_3', 'xinput9_1_0'):
                try:
                    _DLL = ctypes.WinDLL(name)
                    break
                except OSError:
                    continue
    return _DLL


def from_state(p):
    """A Pad from an XInput gamepad record."""
    held = {name for name, bit in BUTTONS.items() if p.wButtons & bit}
    move = stick(max(-1.0, p.sThumbLX / 32767.0), max(-1.0, p.sThumbLY / 32767.0))
    look = stick(max(-1.0, p.sThumbRX / 32767.0), max(-1.0, p.sThumbRY / 32767.0))
    turn = trigger(p.bRightTrigger / 255.0) - trigger(p.bLeftTrigger / 255.0)
    return Pad(move, look, held, turn)


def read(index=None):
    """The first connected controller's state (or controller `index`, 0-3); None with no XInput or no controller."""
    dll = _dll()
    if dll is None:
        return None
    st = _State()
    for i in (range(4) if index is None else (index,)):
        try:
            if dll.XInputGetState(i, ctypes.byref(st)) == 0:
                return from_state(st.Gamepad)
        except OSError:
            return None
    return None
