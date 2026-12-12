"""Punto de entrada del .exe de la interfaz (PyInstaller)."""

import multiprocessing
import sys

import os

# Sin consola (windowed) stdout/stderr son None, también en los procesos hijos: cualquier
# print o aviso de una biblioteca termina en "'NoneType' object has no attribute 'write'".
for _name in ("stdout", "stderr"):
    if getattr(sys, _name) is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))

if __name__ == "__main__":
    multiprocessing.freeze_support()  # los procesos hijos del .exe arrancan por acá
    from negconv.ui.app import run

    sys.exit(run())
