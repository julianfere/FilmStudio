"""Punto de entrada liviano: los procesos de revelado y exportación importan el
módulo principal al arrancar, así que acá no se importa Qt hasta llamar a `main`."""

from __future__ import annotations

import multiprocessing


def main() -> int:
    multiprocessing.freeze_support()
    from .app import run

    return run()
