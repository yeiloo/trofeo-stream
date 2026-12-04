"""Colors and the Qt style sheet for the desktop app."""

BG = "#0d1117"
SIDEBAR = "#10151c"
SURFACE = "#151b23"
SURFACE_HI = "#1b232d"
BORDER = "#242e3a"
BORDER_HI = "#334050"
TEXT = "#e6edf3"
MUTED = "#8b98a8"
FAINT = "#5c6875"
ACCENT = "#22d3ee"
ACCENT_2 = "#3b82f6"
SUCCESS = "#34d399"
WARNING = "#fbbf24"
DANGER = "#f87171"

STYLE = f"""
QWidget {{ color: {TEXT}; font-size: 13px; }}
QMainWindow, QWidget#Root {{ background: {BG}; }}
QWidget#Sidebar {{ background: {SIDEBAR}; border-right: 1px solid {BORDER}; }}
QFrame#Card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QLabel {{ background: transparent; }}
QLabel#AppName {{ font-size: 17px; font-weight: 700; }}
QLabel#Heading {{ font-size: 20px; font-weight: 700; }}
QLabel#CardTitle {{ color: {MUTED}; font-size: 11px; font-weight: 700; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Faint {{ color: {FAINT}; font-size: 12px; }}
QLabel#Value {{ font-weight: 600; }}
QLabel[warn="true"] {{ color: {WARNING}; }}
QLabel#Banner {{ border-radius: 9px; padding: 9px 12px; }}
QLabel#Banner[kind="error"] {{ background: #2a1517; border: 1px solid #5c2a2e; color: #fecaca; }}
QLabel#Banner[kind="info"] {{ background: #0f2530; border: 1px solid #164e63; color: #cffafe; }}
QLabel#Banner[kind="warn"] {{ background: #2a2210; border: 1px solid #5c4813; color: #fde68a; }}

QPushButton {{
    background: {SURFACE_HI}; border: 1px solid {BORDER_HI}; border-radius: 8px;
    padding: 7px 14px; font-weight: 500;
}}
QPushButton:hover {{ background: #222c38; border-color: #3d4b5d; }}
QPushButton:pressed {{ background: #18202a; }}
QPushButton:disabled {{ color: {FAINT}; border-color: {BORDER}; background: {SURFACE}; }}
QPushButton#Ghost {{ background: transparent; border: none; color: {ACCENT}; padding: 4px 6px; }}
QPushButton#Ghost:hover {{ color: #67e8f9; }}
QFrame#ModeTile {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#ModeTile:hover {{ border-color: {BORDER_HI}; background: {SURFACE_HI}; }}
QFrame#ModeTile[selected="true"] {{ border: 2px solid {ACCENT}; background: #10232b; }}
QFrame#ModeTile:disabled {{ background: {SURFACE}; }}
QLabel#ModeTitle {{ font-size: 15px; font-weight: 700; }}
QLabel#ModeGlyph {{ background: #12313b; color: {ACCENT}; border-radius: 10px; font-size: 20px; font-weight: 700; }}
QLabel#ModeGlyph[selected="true"] {{ background: {ACCENT}; color: #04121a; }}
QPushButton#Action {{ min-height: 26px; padding: 9px 18px; font-size: 14px; font-weight: 600; border-radius: 10px; }}
QPushButton#Primary {{
    border: none; border-radius: 12px; padding: 12px 34px; min-height: 22px; min-width: 150px;
    font-size: 15px; font-weight: 700; color: #04121a;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {ACCENT}, stop:1 #60a5fa);
}}
QPushButton#Primary:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #67e8f9, stop:1 #93c5fd); }}
QPushButton#Primary[streaming="true"] {{ background: #f05252; color: white; }}
QPushButton#Primary[streaming="true"]:hover {{ background: #f87171; }}
QPushButton#Primary:disabled {{ background: #23303c; color: {FAINT}; }}

QWidget#Segmented {{ background: #0b1016; border: 1px solid {BORDER}; border-radius: 9px; }}
QPushButton#Segment {{
    background: transparent; border: none; border-radius: 7px; padding: 6px 12px; color: {MUTED};
}}
QPushButton#Segment:hover {{ color: {TEXT}; }}
QPushButton#Segment:checked {{ background: {SURFACE_HI}; color: {TEXT}; border: 1px solid {BORDER_HI}; }}
QPushButton#Segment:disabled {{ color: {FAINT}; }}
QPushButton#Segment:checked:disabled {{ color: {MUTED}; }}

QComboBox, QSpinBox, QDoubleSpinBox {{
    background: #0b1016; border: 1px solid {BORDER_HI}; border-radius: 7px; padding: 5px 9px; min-height: 20px;
}}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: #46566b; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {FAINT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE}; border: 1px solid {BORDER_HI}; selection-background-color: #0e4f5f; outline: 0;
}}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; }}

QSlider::groove:horizontal {{ height: 4px; background: {BORDER_HI}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::sub-page:horizontal:disabled {{ background: {FAINT}; }}
QSlider::handle:horizontal {{
    background: #f8fafc; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; border: none;
}}
QSlider::handle:horizontal:disabled {{ background: {FAINT}; }}

QToolTip {{ background: {SURFACE_HI}; color: {TEXT}; border: 1px solid {BORDER_HI}; padding: 5px; }}
QMenu {{ background: {SURFACE}; border: 1px solid {BORDER_HI}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 5px; }}
QMenu::item:selected {{ background: #0e4f5f; }}
"""
