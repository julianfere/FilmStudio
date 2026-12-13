# PyInstaller: Negconv.exe (interfaz) y negconv-cli.exe (consola) en una sola carpeta.
#   .venv\Scripts\pyinstaller packaging\negconv.spec --noconfirm
# Sale en dist\Negconv\ (se copia o se comprime la carpeta entera).
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"
datas = [(str(SRC / "negconv" / "ui" / "fonts"), "negconv/ui/fonts")]
binaries = collect_dynamic_libs("rawpy")  # raw_r.dll (LibRaw) y vcomp140.dll (OpenMP)

# Cámara (WPD): comtypes genera los módulos de las bibliotecas de tipos la primera vez que se usan, y en el
# .exe no puede escribirlos. Se generan acá, al construir, y se empaquetan.
import sys  # noqa: E402

sys.path.insert(0, str(SRC))
import negconv.core.camera.wpd  # noqa: E402,F401 - genera comtypes.gen.PortableDevice*

hidden = collect_submodules("comtypes.gen") + ["comtypes.client", "negconv.core.camera.wpd",
                                                "negconv.core.camera.nikon"]

# Lo que el programa no usa y PyInstaller arrastraría (achica la carpeta ~150 MB).
excludes = [
    "tkinter", "matplotlib", "IPython", "pytest", "pytestqt", "PIL.ImageTk", "pandas", "scipy",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel", "PySide6.QtQml",
    "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtMultimedia", "PySide6.Qt3DCore", "PySide6.QtPdf",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtNetwork", "PySide6.QtSql", "PySide6.QtTest",
    "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "PySide6.QtSvg", "PySide6.QtDesigner", "PySide6.QtBluetooth",
    "PySide6.QtPositioning", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtWebSockets",
]


def analysis(script):
    return Analysis(
        [str(ROOT / "packaging" / script)],
        pathex=[str(SRC)],
        binaries=binaries,
        datas=datas,
        hiddenimports=hidden,
        excludes=excludes,
        noarchive=False,
    )


gui = analysis("negconv_gui.py")
cli = analysis("negconv_cli.py")
for a in (gui, cli):  # OpenCV trae FFmpeg para video (40 MB): no se usa
    a.binaries = [b for b in a.binaries if "videoio_ffmpeg" not in b[0]]
icon = str(ROOT / "packaging" / "negconv.ico")

gui_exe = EXE(
    PYZ(gui.pure), gui.scripts, [], exclude_binaries=True, name="Negconv", icon=icon,
    console=False, upx=False, version=None,
)
cli_exe = EXE(
    PYZ(cli.pure), cli.scripts, [], exclude_binaries=True, name="negconv-cli", icon=icon,
    console=True, upx=False,
)
coll = COLLECT(
    gui_exe, gui.binaries, gui.datas,
    cli_exe, cli.binaries, cli.datas,
    name="Negconv", upx=False,
)
