"""Genera packaging/negconv.ico con el ícono de la app (el mismo que dibuja la interfaz)."""

import sys
from pathlib import Path


def main() -> None:
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication

    from negconv.ui.widgets import film_icon

    app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841
    out = Path(__file__).with_name("negconv.ico")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    pngs = []
    for s in sizes:
        img: QImage = film_icon(s).toImage()
        tmp = out.with_name(f"_icon{s}.png")
        img.save(str(tmp), "PNG")
        pngs.append(tmp.read_bytes())
        tmp.unlink()
    # ICO con PNG adentro (Windows Vista en adelante)
    import struct
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries, data = b"", b""
    for s, png in zip(sizes, pngs):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    out.write_bytes(header + entries + data)
    print(out)


if __name__ == "__main__":
    main()
