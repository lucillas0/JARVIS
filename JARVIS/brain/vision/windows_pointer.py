"""Mueve y pulsa el puntero de Windows con órdenes del proceso local de Electron."""

import ctypes
import sys
from ctypes import wintypes


class MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("data", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra_info", ctypes.c_size_t),
    ]


class Input(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("mouse", MouseInput)]


def main():
    user32 = ctypes.windll.user32
    user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int)
    click = (Input * 2)(Input(0, MouseInput(flags=2)), Input(0, MouseInput(flags=4)))
    for line in sys.stdin:
        try:
            action, x, y = line.split()
            x, y = int(x), int(y)
        except ValueError:
            continue
        if action not in {"move", "click"}:
            continue
        if user32.SetCursorPos(x, y) and action == "click":
            user32.SendInput(len(click), click, ctypes.sizeof(Input))


if __name__ == "__main__" and sys.platform == "win32":
    main()
