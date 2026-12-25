"""Light / dark palettes and the global stylesheet builder (default light)."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

PALETTES = {
    "light": {
        "bg": "#F5F6F8",
        "surface": "#FFFFFF",
        "surface_alt": "#F0F2F5",
        "surface_hover": "#F3F5F8",
        "border": "#E3E6EB",
        "border_strong": "#D2D7DF",
        "text": "#171A20",
        "text_secondary": "#4B5361",
        "muted": "#8A92A0",
        "accent": "#2F6FED",
        "accent_hover": "#255FD6",
        "accent_soft": "#EAF1FF",
        "on_accent": "#FFFFFF",
        "danger": "#E5484D",
        "danger_hover": "#D23B40",
        "danger_soft": "#FDECEC",
        "success": "#1F9D61",
        "shadow": "#40000000",
        "vinyl": "#17191E",
        "vinyl_ring": "#2B2F38",
        "glyph": "#A3AAB6",
        "glyph_active": "#2F6FED",
        "row_playing_bg": "#F2F6FF",
        "scrim": "#66000000",
    },
    "dark": {
        "bg": "#0E1014",
        "surface": "#15181E",
        "surface_alt": "#1C2029",
        "surface_hover": "#1F232D",
        "border": "#262B35",
        "border_strong": "#333A47",
        "text": "#ECEFF4",
        "text_secondary": "#B7BECB",
        "muted": "#838C9D",
        "accent": "#6C9BFF",
        "accent_hover": "#82AAFF",
        "accent_soft": "#1C2A44",
        "on_accent": "#0B1220",
        "danger": "#FF6B6B",
        "danger_hover": "#FF8080",
        "danger_soft": "#3A1F23",
        "success": "#4CC38A",
        "shadow": "#99000000",
        "vinyl": "#15171C",
        "vinyl_ring": "#2A2E37",
        "glyph": "#7D8696",
        "glyph_active": "#82AAFF",
        "row_playing_bg": "#18202E",
        "scrim": "#99000000",
    },
}

_current = "light"


def set_current(name: str) -> None:
    global _current
    _current = "dark" if name == "dark" else "light"


def current() -> str:
    return _current


def is_dark() -> bool:
    return _current == "dark"


def color(key: str, alpha: int | None = None) -> QColor:
    c = QColor(PALETTES[_current][key])
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def hexc(key: str) -> str:
    return PALETTES[_current][key]


def apply_palette(app: QApplication) -> None:
    p = QPalette()
    p.setColor(QPalette.Window, color("bg"))
    p.setColor(QPalette.WindowText, color("text"))
    p.setColor(QPalette.Base, color("surface"))
    p.setColor(QPalette.AlternateBase, color("surface_alt"))
    p.setColor(QPalette.Text, color("text"))
    p.setColor(QPalette.Button, color("surface"))
    p.setColor(QPalette.ButtonText, color("text"))
    p.setColor(QPalette.Highlight, color("accent"))
    p.setColor(QPalette.HighlightedText, color("on_accent"))
    p.setColor(QPalette.ToolTipBase, color("surface"))
    p.setColor(QPalette.ToolTipText, color("text"))
    p.setColor(QPalette.PlaceholderText, color("muted"))
    app.setPalette(p)


def build_qss() -> str:
    t = PALETTES[_current]
    return f"""
    * {{ outline: 0; }}
    QWidget {{ color: {t['text']}; font-size: 14px; }}
    QWidget#rootBg, QDialog#dialogRoot {{ background: {t['bg']}; }}
    QWidget#page {{ background: {t['bg']}; }}
    QWidget#topBar {{ background: {t['surface']}; border-bottom: 1px solid {t['border']}; }}
    QWidget#miniBar {{ background: {t['surface']}; border-top: 1px solid {t['border']}; }}
    QLabel {{ background: transparent; }}
    QLabel#muted {{ color: {t['muted']}; }}
    QLabel#secondary {{ color: {t['text_secondary']}; }}
    QLabel#pageTitle {{ font-size: 22px; font-weight: 700; }}
    QLabel#sectionTitle {{ font-size: 15px; font-weight: 600; }}
    QLabel#dialogTitle {{ font-size: 18px; font-weight: 700; }}
    QLabel#toast {{
        background: {t['text']}; color: {t['bg']};
        border-radius: 10px; padding: 9px 18px; font-size: 13px; font-weight: 500;
    }}
    QPushButton {{
        background: transparent; color: {t['text']}; border: none;
        border-radius: 8px; padding: 7px 12px; font-size: 13px; font-weight: 500;
    }}
    QPushButton:hover {{ background: {t['surface_alt']}; }}
    QPushButton:pressed {{ background: {t['border']}; }}
    QPushButton:disabled {{ color: {t['muted']}; background: transparent; }}
    QPushButton#primary {{
        background: {t['accent']}; color: {t['on_accent']}; padding: 8px 20px; font-weight: 600;
    }}
    QPushButton#primary:hover {{ background: {t['accent_hover']}; }}
    QPushButton#primary:disabled {{ background: {t['surface_alt']}; color: {t['muted']}; }}
    QPushButton#secondary {{
        background: {t['surface']}; border: 1px solid {t['border']};
        color: {t['text']}; padding: 7px 14px;
    }}
    QPushButton#secondary:hover {{ background: {t['surface_alt']}; border-color: {t['border_strong']}; }}
    QPushButton#secondary:disabled {{ color: {t['muted']}; background: transparent; border-color: {t['border']}; }}
    QPushButton#danger {{
        background: {t['danger']}; color: #FFFFFF; padding: 8px 20px; font-weight: 600;
    }}
    QPushButton#danger:hover {{ background: {t['danger_hover']}; }}
    QPushButton#danger:disabled {{ background: {t['surface_alt']}; color: {t['muted']}; }}
    QPushButton#dangerSoft {{
        background: {t['danger_soft']}; color: {t['danger']}; padding: 7px 14px; font-weight: 600;
    }}
    QPushButton#dangerSoft:hover {{ background: {t['danger']}; color: #FFFFFF; }}
    QPushButton#dangerSoft:disabled {{ background: {t['surface_alt']}; color: {t['muted']}; }}
    QPushButton#link {{
        color: {t['accent']}; padding: 4px 6px; font-weight: 600; font-size: 13px;
    }}
    QPushButton#link:hover {{ background: {t['accent_soft']}; }}
    QPushButton#pill {{
        background: {t['surface_alt']}; color: {t['text_secondary']};
        border-radius: 15px; padding: 5px 14px; font-size: 12px;
    }}
    QPushButton#pill:hover {{ background: {t['border']}; }}
    QPushButton#pill:checked {{ background: {t['accent_soft']}; color: {t['accent']}; font-weight: 600; }}
    QPushButton#seg {{
        background: transparent; color: {t['muted']};
        border-radius: 7px; padding: 6px 18px; font-size: 13px; font-weight: 500;
    }}
    QPushButton#seg:checked {{ background: {t['surface']}; color: {t['text']}; font-weight: 600; }}
    QPushButton#iconBtn {{
        background: transparent; border-radius: 8px; padding: 0px;
    }}
    QPushButton#iconBtn:hover {{ background: {t['surface_alt']}; }}
    QPushButton#iconBtn:pressed {{ background: {t['border']}; }}
    QPushButton#tabBtn {{
        background: transparent; color: {t['text_secondary']};
        padding: 8px 18px; border-radius: 10px; font-size: 14px; font-weight: 500;
    }}
    QPushButton#tabBtn:hover {{ background: {t['surface_alt']}; color: {t['text']}; }}
    QPushButton#tabBtn:checked {{ background: {t['accent_soft']}; color: {t['accent']}; font-weight: 700; }}
    QPushButton#pageTitleBtn {{
        background: transparent; border: none; padding: 0px; text-align: left;
        font-size: 22px; font-weight: 700; color: {t['text']}; border-radius: 6px;
    }}
    QPushButton#pageTitleBtn:hover {{ color: {t['accent']}; background: transparent; }}
    QPushButton#pageTitleBtn:pressed {{ background: transparent; }}
    QPushButton#pageTitleBtn:disabled {{ color: {t['text']}; background: transparent; }}
    QLineEdit#searchBox {{ padding: 7px 8px; border-radius: 10px; background: {t['surface']}; }}
    QLineEdit, QPlainTextEdit, QTextEdit {{
        background: {t['surface']}; color: {t['text']};
        border: 1px solid {t['border']}; border-radius: 9px;
        padding: 8px 10px; selection-background-color: {t['accent']}; selection-color: {t['on_accent']};
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border: 1px solid {t['accent']}; }}
    QLineEdit:disabled, QPlainTextEdit:disabled {{ color: {t['muted']}; background: {t['surface_alt']}; }}
    QLineEdit#searchBoxX {{ padding-left: 32px; border-radius: 10px; background: {t['surface']}; }}
    QScrollArea {{ background: transparent; border: none; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QWidget#card {{
        background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 12px;
    }}
    QWidget#fieldBox {{ background: {t['surface_alt']}; border-radius: 10px; }}
    QWidget#softPanel {{ background: {t['surface_alt']}; border-radius: 12px; }}
    QLabel#fieldLabel {{ color: {t['muted']}; font-size: 12px; }}
    QCheckBox {{ spacing: 8px; color: {t['text']}; font-size: 13px; }}
    QCheckBox::indicator {{
        width: 16px; height: 16px; border-radius: 4px;
        border: 1px solid {t['border_strong']}; background: {t['surface']};
    }}
    QCheckBox::indicator:hover {{ border-color: {t['accent']}; }}
    QCheckBox::indicator:checked {{ background: {t['accent']}; border-color: {t['accent']}; }}
    QSlider {{ background: transparent; height: 20px; }}
    QSlider::groove:horizontal {{ height: 4px; background: {t['border']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {t['accent']}; border-radius: 2px; }}
    QSlider::add-page:horizontal {{ background: {t['border']}; border-radius: 2px; }}
    QSlider::handle:horizontal {{
        width: 12px; height: 12px; margin: -5px 0; border-radius: 7px;
        background: {t['surface']}; border: 2px solid {t['accent']};
    }}
    QSlider::handle:horizontal:hover {{ background: {t['accent']}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px 1px 2px 1px; }}
    QScrollBar::handle:vertical {{
        background: {t['border_strong']}; min-height: 36px; border-radius: 4px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {t['muted']}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {t['border_strong']}; min-width: 36px; border-radius: 4px; }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
    QMenu {{
        background: {t['surface']}; border: 1px solid {t['border']};
        border-radius: 10px; padding: 6px; color: {t['text']};
    }}
    QMenu::item {{
        padding: 8px 22px 8px 14px; border-radius: 6px; font-size: 13px;
    }}
    QMenu::item:selected {{ background: {t['accent_soft']}; color: {t['text']}; }}
    QMenu::item:disabled {{ color: {t['muted']}; }}
    QMenu::separator {{ height: 1px; background: {t['border']}; margin: 5px 8px; }}
    QToolTip {{
        background: {t['text']}; color: {t['bg']}; border: none;
        border-radius: 6px; padding: 5px 8px; font-size: 12px;
    }}
    QListWidget {{ background: transparent; border: none; }}
    QFrame#dialogCard {{
        background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 16px;
    }}
    QFrame#itemCard {{
        background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 11px;
    }}
    QListWidget#pickList {{
        background: {t['surface_alt']}; border-radius: 11px; padding: 5px;
    }}
    QListWidget#pickList::item {{
        padding: 9px 10px; border-radius: 8px; color: {t['text']}; font-size: 13px;
    }}
    QListWidget#pickList::item:hover {{ background: {t['surface_hover']}; }}
    QListWidget#pickList::item:selected {{ background: {t['accent_soft']}; color: {t['accent']}; }}
    QListWidget#pickList::indicator {{
        width: 16px; height: 16px; border-radius: 4px;
        border: 1px solid {t['border_strong']}; background: {t['surface']};
    }}
    QListWidget#pickList::indicator:hover {{ border-color: {t['accent']}; }}
    QListWidget#pickList::indicator:checked {{ background: {t['accent']}; border-color: {t['accent']}; }}
    QLabel#errorText {{ color: {t['danger']}; font-size: 12px; }}
    QLabel#badgeOk {{
        color: {t['accent']}; background: {t['accent_soft']}; border-radius: 8px;
        padding: 2px 8px; font-size: 11px; font-weight: 600;
    }}
    QLabel#badgeMuted {{
        color: {t['muted']}; background: {t['surface_alt']}; border-radius: 8px;
        padding: 2px 8px; font-size: 11px;
    }}
    QCheckBox#pickCheck {{
        padding: 9px 10px; border-radius: 8px; font-size: 13px; color: {t['text']};
    }}
    QCheckBox#pickCheck:hover {{ background: {t['surface_alt']}; }}
    QCheckBox#pickCheck:checked {{ background: {t['accent_soft']}; }}
    QPushButton#listBtn {{
        text-align: left; padding: 10px 12px; background: {t['surface_alt']};
        border-radius: 9px; color: {t['text']}; font-size: 13px;
    }}
    QPushButton#listBtn:hover {{ background: {t['accent_soft']}; color: {t['accent']}; }}
    QPushButton#listBtnCurrent {{
        text-align: left; padding: 10px 12px; background: {t['accent_soft']};
        border-radius: 9px; color: {t['accent']}; font-size: 13px; font-weight: 600;
    }}
    QPushButton#listBtnCurrent:hover {{ background: {t['accent_soft']}; }}
    """
