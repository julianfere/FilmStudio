"""Sistema visual (docs/design/spec.md): gris neutro sin tinte y un solo acento ámbar."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QWidget

BG = "#18181A"  # fondo de la app
PHOTO_BG = "#121214"  # área de foto y diálogo
PANEL = "#1F1F22"  # paneles y barras
CONTROL = "#26262A"
CONTROL_HOVER = "#2E2E33"
BORDER = "#303034"
BORDER_STRONG = "#3A3A40"
TEXT = "#E6E6E8"
TEXT_MUTED = "#A6A6AE"
ACCENT = "#E5A443"
ACCENT_HOVER = "#EDB45E"
ACCENT_LIGHT = "#F2C27A"
NOTICE_BG = "#2C2620"
REVIEW_BAR = "#1E1A16"
OK = "#8FC79A"
ERROR = "#E58A7A"

FONT_UI = "Inter"
FONT_MONO = "JetBrains Mono"
_FALLBACK_UI = "Segoe UI"
_FALLBACK_MONO = "Consolas"

FONTS_DIR = Path(__file__).with_name("fonts")


def qcolor(hex_: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_)
    c.setAlphaF(alpha)
    return c


def load_fonts() -> tuple[str, str]:
    """Registra Inter y JetBrains Mono (incluidas, licencia OFL). Si faltan, usa las de Windows."""
    families: set[str] = set()
    for f in sorted(FONTS_DIR.glob("*.ttf")):
        fid = QFontDatabase.addApplicationFont(str(f))
        if fid >= 0:
            families.update(QFontDatabase.applicationFontFamilies(fid))
    global FONT_UI, FONT_MONO
    FONT_UI = "Inter" if "Inter" in families else _FALLBACK_UI
    FONT_MONO = "JetBrains Mono" if "JetBrains Mono" in families else _FALLBACK_MONO
    return FONT_UI, FONT_MONO


def mono(size: int = 12, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(FONT_MONO)
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


def ui_font(size: int = 13, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(FONT_UI)
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


def section_font() -> QFont:
    f = ui_font(11, QFont.Weight.DemiBold)
    f.setCapitalization(QFont.Capitalization.AllUppercase)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
    return f


def set_prop(w: QWidget, name: str, value) -> None:
    """Cambia una propiedad usada por la hoja de estilos y vuelve a aplicar el estilo."""
    w.setProperty(name, value)
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def stylesheet() -> str:
    return f"""
* {{ font-family: "{FONT_UI}"; font-size: 13px; color: {TEXT}; outline: none; }}
QMainWindow, #app {{ background: {BG}; }}
QToolTip {{ background: {CONTROL}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; padding: 4px 8px; }}

#header, #viewerHeader {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
#sidePanel {{ background: {BG}; border-right: 1px solid {BORDER}; }}
#rightPanel {{ background: {BG}; border-left: 1px solid {BORDER}; }}
#filterBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
#statusBar {{ background: {BG}; border-top: 1px solid {BORDER}; }}
#statusBar QLabel {{ color: {TEXT_MUTED}; }}
#reviewBar {{ background: {REVIEW_BAR}; border-bottom: 1px solid {BORDER}; }}
#photoArea {{ background: {PHOTO_BG}; }}
#reviewBanner {{ background: {NOTICE_BG}; border: 1px solid #4A3B26; border-radius: 6px; }}
#reviewBanner QLabel {{ color: {ACCENT_LIGHT}; }}
#notice {{ background: {NOTICE_BG}; border-radius: 6px; }}
#notice QLabel {{ color: {ACCENT_LIGHT}; }}
#noticeNeutral {{ background: {PANEL}; border-radius: 6px; }}
#baseCard {{ background: {PANEL}; border-radius: 8px; }}
#warnBox {{ background: {NOTICE_BG}; border-radius: 6px; }}
#warnBox QLabel {{ color: {ACCENT_LIGHT}; font-size: 12px; }}
#separator {{ background: {BORDER}; max-height: 1px; min-height: 1px; }}

QLabel[role="muted"] {{ color: {TEXT_MUTED}; }}
QLabel[role="faint"] {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel[role="section"] {{ color: {TEXT_MUTED}; }}
QLabel[role="title"] {{ font-size: 22px; font-weight: 600; }}
QLabel[role="accent"] {{ color: {ACCENT_LIGHT}; }}
QLabel[role="error"] {{ color: {ERROR}; font-size: 12px; }}

QLineEdit#path {{
    background: {PHOTO_BG}; border: 1px solid {BORDER}; border-radius: 6px;
    padding: 0 12px; min-height: 32px; color: {TEXT};
}}

QPushButton {{
    background: {CONTROL}; border: 1px solid {BORDER_STRONG}; border-radius: 6px;
    padding: 0 16px; min-height: 38px;
}}
QPushButton:hover {{ background: {CONTROL_HOVER}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: #6A6A72; background: {PANEL}; border-color: {BORDER}; }}
QPushButton[primary="true"] {{ background: {ACCENT}; color: #1A1408; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton[primary="true"]:disabled {{ background: #5A4524; border-color: #5A4524; color: #2A2014; }}
QPushButton[kind="dashed"] {{ background: transparent; border: 1px dashed {BORDER_STRONG}; }}
QPushButton[kind="dashed"]:hover {{ background: {PANEL}; }}
QPushButton[kind="dashed"]:checked {{ border-color: {ACCENT}; color: {ACCENT_LIGHT}; background: {NOTICE_BG}; }}
QPushButton[kind="link"] {{
    background: transparent; border: none; color: {ACCENT}; min-height: 0; padding: 2px 6px;
}}
QPushButton[kind="link"]:hover {{ color: {ACCENT_HOVER}; }}
QPushButton[kind="link"]:disabled {{ color: #6A5530; background: transparent; }}
QPushButton[kind="pill"] {{
    border-radius: 17px; min-height: 32px; padding: 0 18px; background: {PANEL}; border: 1px solid {BORDER};
}}
QPushButton[kind="pill"]:checked {{ background: {NOTICE_BG}; border: 1px solid {ACCENT}; color: {ACCENT_LIGHT}; }}
QPushButton[kind="seg"] {{
    border-radius: 0; min-height: 34px; padding: 0 18px; background: {PANEL}; border: 1px solid {BORDER};
    color: {TEXT_MUTED};
}}
QPushButton[kind="seg"]:checked {{ background: #5C4423; color: {ACCENT_LIGHT}; border-color: #5C4423; }}
QPushButton[kind="seg"][pos="left"] {{ border-top-left-radius: 6px; border-bottom-left-radius: 6px; }}
QPushButton[kind="seg"][pos="right"] {{ border-top-right-radius: 6px; border-bottom-right-radius: 6px; }}
QPushButton[kind="option"] {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; min-height: 42px; color: {TEXT_MUTED};
}}
QPushButton[kind="option"]:checked {{ background: {NOTICE_BG}; border: 1px solid {ACCENT}; color: {ACCENT_LIGHT}; }}
QPushButton[kind="back"] {{ padding: 0 14px 0 10px; min-height: 34px; background: {BG}; border: 1px solid {BORDER}; }}

#optionCard {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; }}
#optionCard:hover {{ border-color: {BORDER_STRONG}; }}
#optionCard[selected="true"] {{ background: {NOTICE_BG}; border: 1px solid {ACCENT}; }}
#optionCard[enabled="false"] QLabel {{ color: #6A6A72; }}
#optionCard QLabel[role="cardTitle"] {{ font-weight: 600; font-size: 14px; }}
#optionCard QLabel[role="cardSub"] {{ color: {TEXT_MUTED}; }}

QSlider::groove:horizontal {{ height: 4px; background: {CONTROL}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: #6B5126; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {ACCENT}; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px;
    border: 2px solid {BG};
}}
QSlider::handle:horizontal:disabled {{ background: #5A4524; }}

QCheckBox {{ spacing: 10px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 4px; border: 1px solid {BORDER_STRONG}; background: {CONTROL}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{_check_svg()}"); }}

QComboBox {{ background: {CONTROL}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; border-radius: 6px;
             min-height: 34px; padding: 0 28px 0 10px; }}
QComboBox:hover {{ background: {CONTROL_HOVER}; }}
QComboBox:disabled {{ color: {TEXT_MUTED}; background: {PANEL}; border-color: {BORDER}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{_svg_file("chevron", _CHEVRON_SVG)}"); width: 10px; height: 10px; }}
QComboBox::down-arrow:disabled {{ image: none; }}
QComboBox QAbstractItemView {{ background: {CONTROL}; color: {TEXT}; border: 1px solid {BORDER_STRONG};
                               selection-background-color: {NOTICE_BG}; selection-color: {ACCENT_LIGHT}; outline: 0; }}

QProgressBar {{ background: {CONTROL}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}

QScrollArea, QListView, QListWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER_STRONG}; border-radius: 3px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_STRONG}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QMenu {{ background: {PANEL}; border: 1px solid {BORDER_STRONG}; padding: 6px; }}
QMenu::item {{ padding: 7px 18px; border-radius: 4px; font-family: "{FONT_MONO}"; font-size: 12px; }}
QMenu::item:selected {{ background: {NOTICE_BG}; color: {ACCENT_LIGHT}; }}
QMenu::item:disabled {{ color: {TEXT_MUTED}; font-family: "{FONT_UI}"; font-size: 11px; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}
QPushButton::menu-indicator {{ subcontrol-position: right center; right: 10px; }}
QDialog {{ background: {PHOTO_BG}; }}
#dialogCard {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
#infoBox {{ background: {CONTROL}; border-radius: 6px; }}
QMessageBox {{ background: {PANEL}; }}
QMessageBox QLabel {{ color: {TEXT}; }}
"""


_CHECK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 18 18">'
    '<path d="M4 9.5l3.2 3.2L14 5.8" fill="none" stroke="#1A1408" stroke-width="2.2" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


_CHEVRON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 10 10">'
    f'<path d="M2 3.5l3 3 3-3" fill="none" stroke="{TEXT_MUTED}" stroke-width="1.5" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


def _svg_file(name: str, svg: str) -> str:
    import tempfile

    p = Path(tempfile.gettempdir()) / f"negconv-{name}.svg"
    if not p.exists() or p.read_text(encoding="utf-8") != svg:
        p.write_text(svg, encoding="utf-8")
    return p.as_posix()


def _check_svg() -> str:
    return _svg_file("check", _CHECK_SVG)


def apply(app: QApplication) -> None:
    load_fonts()
    app.setStyle("Fusion")
    app.setFont(ui_font(13))
    app.setStyleSheet(stylesheet())
