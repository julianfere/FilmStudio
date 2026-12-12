"""Punto de entrada del .exe de consola (PyInstaller)."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from negconv.cli import main

    sys.exit(main())
