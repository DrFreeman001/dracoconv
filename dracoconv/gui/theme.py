"""Application-wide colour themes, including the native system preference."""
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QAbstractSpinBox, QApplication

THEMES = ('system', 'light', 'dark')
_ACCENT = '#38bdf8'
_ACCENT_LIGHT = '#0284c7'
_ACCENT_2 = '#6366f1'
#: Couleurs d'état (clair, sombre) alignées sur le Design System PolyVault 3D.
_STATUS = {
    'done': ('#059669', '#10b981'), 'action': ('#d97706', '#f59e0b'), 'error': ('#dc2626', '#ef4444'),
    'running': ('#0284c7', '#38bdf8'), 'idle': ('#64748b', '#64748b'), 'locked': ('#cbd5e1', '#334155'),
}


def is_dark() -> bool:
    return QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128


def status_color(status: str) -> QColor:
    return QColor(_STATUS[status][is_dark()])


def badge(status: str, text: str = '', size: int = 22) -> QIcon:
    """Pastille ronde de la couleur de l'état, avec un signe ou un numéro au centre."""
    scale = 3  # nette sur les écrans à 150 % et plus
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(status_color(status))
    painter.drawEllipse(QRectF(1, 1, size - 2, size - 2))
    if text:
        font = QFont(QApplication.font())
        font.setPixelSize(round(size * 0.58))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor('#0b0e16' if is_dark() and status != 'locked' else '#ffffff'))
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    icon = QIcon(pixmap)
    icon.addPixmap(pixmap, QIcon.Mode.Selected)  # sans la teinte que Qt pose sur la ligne choisie
    return icon


def brand_pixmap(size: int = 26) -> QPixmap:
    """Emblème hexagonal isométrique PolyVault 3D (Cyan #38bdf8 + Indigo #6366f1)."""
    scale = 3
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 32.0
    hex_pts = QPolygonF([
        QPointF(16 * s, 2 * s), QPointF(29 * s, 9.5 * s), QPointF(29 * s, 22.5 * s),
        QPointF(16 * s, 30 * s), QPointF(3 * s, 22.5 * s), QPointF(3 * s, 9.5 * s),
    ])
    accent = QColor('#38bdf8' if is_dark() else '#0284c7')
    accent2 = QColor('#6366f1' if is_dark() else '#4f46e5')
    painter.setBrush(QColor(56, 189, 248, 38))
    painter.setPen(QPen(accent, 2.2 * s))
    painter.drawPolygon(hex_pts)
    painter.setPen(QPen(accent, 1.8 * s))
    painter.drawLine(QPointF(3 * s, 9.5 * s), QPointF(16 * s, 17 * s))
    painter.drawLine(QPointF(16 * s, 17 * s), QPointF(29 * s, 9.5 * s))
    painter.setPen(QPen(accent2, 2.1 * s))
    painter.drawLine(QPointF(16 * s, 17 * s), QPointF(16 * s, 30 * s))
    painter.end()
    return pixmap


def apply_theme(name: str, system_scheme=None) -> None:
    app = QApplication.instance()
    if name not in THEMES:
        name = 'system'
    scheme = {'system': Qt.ColorScheme.Unknown, 'light': Qt.ColorScheme.Light, 'dark': Qt.ColorScheme.Dark}[name]
    if system_scheme is None:
        app.styleHints().setColorScheme(scheme)
    app.setStyle('Fusion')
    effective_scheme = system_scheme if system_scheme is not None else app.styleHints().colorScheme()
    dark = name == 'dark' or (name == 'system' and effective_scheme == Qt.ColorScheme.Dark)
    palette = QPalette()
    colors = {
        'Window': '#0b0e16' if dark else '#f1f5f9',
        'WindowText': '#f1f5f9' if dark else '#0f172a',
        'Base': '#080b12' if dark else '#ffffff',
        'AlternateBase': '#161d2e' if dark else '#e2e8f0',
        'Text': '#f1f5f9' if dark else '#0f172a',
        'Button': '#1e273d' if dark else '#e2e8f0',
        'ButtonText': '#f1f5f9' if dark else '#0f172a',
        'ToolTipBase': '#1e273d' if dark else '#ffffff',
        'ToolTipText': '#f1f5f9' if dark else '#0f172a',
        'Highlight': _ACCENT if dark else _ACCENT_LIGHT, 'HighlightedText': '#0b0e16' if dark else '#ffffff',
        'Link': '#38bdf8' if dark else '#0284c7',
        'PlaceholderText': '#94a3b8' if dark else '#64748b',
    }
    for role, value in colors.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
    for role in ('Text', 'WindowText', 'ButtonText'):
        palette.setColor(QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, role), QColor('#64748b' if dark else '#94a3b8'))
    app.setPalette(palette)
    app.setFont(_font())
    app.setStyleSheet(_stylesheet(dark))


def pad_spin_boxes(window) -> None:
    """Écarte le nombre du bord des compteurs : la feuille de style n'agit pas sur leur champ interne."""
    for box in window.findChildren(QAbstractSpinBox):
        box.lineEdit().setTextMargins(6, 0, 0, 0)


def _font() -> QFont:
    """Police de Windows 11, ou celle de Windows 10 ; celle du système ailleurs."""
    families = set(QFontDatabase.families())
    font = QFont(QApplication.font())
    family = next((f for f in ('Segoe UI Variable Text', 'Segoe UI') if f in families), None)
    if family:
        font.setFamily(family)
    font.setPointSizeF(9.5)
    return font


def _stylesheet(dark: bool) -> str:
    """PolyVault 3D Obsidian & Light Studio Design System pour DracoConv."""
    c = {
        'surface': '#111623' if dark else '#ffffff',
        'card': '#161d2e' if dark else '#ffffff',
        'border': '#243047' if dark else '#cbd5e1',
        'button': '#1e273d' if dark else '#f8fafc',
        'hover': '#26324d' if dark else '#e2e8f0',
        'pressed': '#1c253a' if dark else '#cbd5e1',
        'muted': '#94a3b8' if dark else '#475569',
        'disabled': '#64748b' if dark else '#94a3b8',
        'selected': 'rgba(56, 189, 248, 0.20)' if dark else 'rgba(2, 132, 199, 0.14)',
        'selected_end': 'rgba(99, 102, 241, 0.12)' if dark else 'rgba(79, 70, 229, 0.08)',
        'text': '#f1f5f9' if dark else '#0f172a',
        'accent': '#38bdf8' if dark else '#0284c7',
        'accent2': '#6366f1' if dark else '#4f46e5',
        'accent_hover': '#7dd3fc' if dark else '#0369a1',
        'success': '#34d399' if dark else '#059669',
        'link': '#38bdf8' if dark else '#0284c7',
        'assets': (Path(__file__).parent / 'assets').as_posix(), 'arrow': 'light' if dark else 'dark',
        'outline': '#475569' if dark else '#94a3b8',
        'scroll': '#334155' if dark else '#cbd5e1',
        'accent_off': '#1e293b' if dark else '#cbd5e1',
        'field': '#0b0e16' if dark else '#f8fafc',
        'pv_card_start': '#0b0e16' if dark else '#f8fafc',
        'pv_card_end': '#161d2e' if dark else '#eef2ff',
        'pv_card_border': 'rgba(56, 189, 248, 0.35)' if dark else 'rgba(2, 132, 199, 0.30)',
        'pv_btn_start': 'rgba(56, 189, 248, 0.22)' if dark else 'rgba(2, 132, 199, 0.14)',
        'pv_btn_end': 'rgba(99, 102, 241, 0.24)' if dark else 'rgba(79, 70, 229, 0.14)',
        'pv_btn_hover_start': 'rgba(56, 189, 248, 0.34)' if dark else 'rgba(2, 132, 199, 0.24)',
        'pv_btn_hover_end': 'rgba(99, 102, 241, 0.36)' if dark else 'rgba(79, 70, 229, 0.24)',
        'pv_live_bg': 'rgba(16, 185, 129, 0.18)' if dark else 'rgba(5, 150, 105, 0.14)',
        'pv_live_border': 'rgba(16, 185, 129, 0.45)' if dark else 'rgba(5, 150, 105, 0.35)',
        'pv_inst_bg': 'rgba(56, 189, 248, 0.16)' if dark else 'rgba(2, 132, 199, 0.12)',
        'pv_inst_border': 'rgba(56, 189, 248, 0.40)' if dark else 'rgba(2, 132, 199, 0.32)',
    }
    return """
    QMenuBar { background: %(surface)s; border-bottom: 1px solid %(border)s; padding: 2px 6px; }
    QMenuBar::item { padding: 4px 10px; border-radius: 6px; color: %(text)s; }
    QMenuBar::item:selected { background: %(hover)s; }
    QMenu { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px; padding: 4px; }
    QMenu::item { padding: 6px 20px; border-radius: 6px; }
    QMenu::item:selected { background: %(hover)s; }
    QGroupBox { background: %(card)s; border: 1px solid %(border)s; border-radius: 12px;
                margin-top: 22px; padding: 0; font-weight: 600; }
    QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 6px;
                       padding: 0 4px 4px 4px; color: %(text)s; }
    QFrame#sidebarPanel { background: %(surface)s; border: 1px solid %(border)s; border-radius: 12px; }
    QFrame#polyvaultCard {
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 %(pv_card_start)s, stop:1 %(pv_card_end)s);
        border: 1px solid %(pv_card_border)s; border-radius: 10px; }
    QLabel#polyvaultTitle { font-size: 8.5pt; font-weight: 700; color: %(text)s; }
    QLabel#polyvaultBadge {
        border-radius: 9px; padding: 2px 8px; font-size: 7.5pt; font-weight: 700;
        background: %(field)s; color: %(muted)s; border: 1px solid %(border)s; }
    QLabel#polyvaultBadge[state="running"] {
        background: %(pv_live_bg)s; color: %(success)s; border: 1px solid %(pv_live_border)s; }
    QLabel#polyvaultBadge[state="installed"] {
        background: %(pv_inst_bg)s; color: %(accent)s; border: 1px solid %(pv_inst_border)s; }
    QPushButton#polyvaultOpenBtn {
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 %(pv_btn_start)s, stop:1 %(pv_btn_end)s);
        border: 1px solid %(accent)s; border-radius: 8px; padding: 6px 10px; font-weight: 700; color: %(text)s; }
    QPushButton#polyvaultOpenBtn:hover {
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 %(pv_btn_hover_start)s, stop:1 %(pv_btn_hover_end)s); }
    QFrame#summaryBar { background: %(surface)s; border: 1px solid %(border)s; border-radius: 12px; }
    QLabel#brandTitle { font-size: 11.5pt; font-weight: 700; color: %(text)s; }
    QLabel#brandSub { color: %(muted)s; font-size: 8pt; font-weight: 600; }
    QLabel#caption { color: %(muted)s; font-size: 8pt; font-weight: 600; text-transform: uppercase; }
    QLabel#figure { font-size: 11.5pt; font-weight: 700; color: %(text)s; }
    QLabel#savedFigure { font-size: 11.5pt; font-weight: 700; color: %(success)s; }
    QPushButton { background: %(button)s; border: 1px solid %(border)s; border-radius: 8px; padding: 6px 14px;
                  font-weight: 600; }
    QPushButton:hover { background: %(hover)s; border-color: %(accent)s; }
    QPushButton:pressed { background: %(pressed)s; }
    QPushButton:focus { border-color: %(accent)s; }
    QPushButton:disabled { color: %(disabled)s; background: transparent; border-color: %(border)s; }
    QPushButton#pillBtn { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px;
                          padding: 6px 10px; font-weight: 700; min-width: 34px; }
    QPushButton#pillBtn:hover { border-color: %(accent)s; background: %(hover)s; }
    QPushButton#primary { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 %(accent)s, stop:1 %(accent2)s);
                          border: none; color: #ffffff; font-weight: 700; border-radius: 8px; padding: 8px 20px; }
    QPushButton#primary:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 %(accent_hover)s, stop:1 %(accent2)s); }
    QPushButton#primary:focus { border: 2px solid %(text)s; padding: 6px 18px; }
    QPushButton#primary:disabled { background: %(accent_off)s; border: 1px solid %(border)s; color: %(disabled)s; }
    QLineEdit { background: %(field)s; border: 1px solid %(border)s; border-radius: 8px; padding: 5px 8px; }
    QLineEdit:focus { border-color: %(accent)s; }
    QComboBox { background: %(field)s; border: 1px solid %(border)s; border-radius: 8px; padding: 5px 10px;
                min-height: 18px; }
    QComboBox:hover { border-color: %(accent)s; }
    QComboBox:focus { border-color: %(accent)s; }
    QComboBox:disabled { color: %(disabled)s; background: transparent; }
    QComboBox::drop-down { border: none; width: 26px; }
    QComboBox::down-arrow { image: url("%(assets)s/down-%(arrow)s.png"); width: 14px; height: 14px; }
    QComboBox QAbstractItemView { background: %(card)s; border: 1px solid %(border)s; padding: 4px; }
    QSpinBox, QDoubleSpinBox { background: %(field)s; border: 1px solid %(border)s; border-radius: 8px;
                               padding: 4px 22px 4px 8px; min-height: 18px; }
    QSpinBox:focus, QDoubleSpinBox:focus { border-color: %(accent)s; }
    QSpinBox:disabled, QDoubleSpinBox:disabled { color: %(disabled)s; }
    QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { border: none; background: transparent; width: 20px;
                                                                 subcontrol-origin: border; }
    QAbstractSpinBox::up-button { subcontrol-position: top right; margin-top: 2px; }
    QAbstractSpinBox::down-button { subcontrol-position: bottom right; margin-bottom: 2px; }
    QAbstractSpinBox::up-arrow { image: url("%(assets)s/up-%(arrow)s.png"); width: 11px; height: 11px; }
    QAbstractSpinBox::down-arrow { image: url("%(assets)s/down-%(arrow)s.png"); width: 11px; height: 11px; }
    QCheckBox, QRadioButton { spacing: 8px; }
    QCheckBox::indicator, QTreeView::indicator { width: 16px; height: 16px; border: 1px solid %(outline)s;
                                                 border-radius: 4px; background: %(field)s; }
    QCheckBox::indicator:hover, QTreeView::indicator:hover, QRadioButton::indicator:hover { border-color: %(accent)s; }
    QCheckBox::indicator:checked, QTreeView::indicator:checked {
        background: %(accent)s; border-color: %(accent)s; image: url("%(assets)s/check-white.png"); }
    QCheckBox::indicator:disabled { border-color: %(border)s; }
    QCheckBox::indicator:checked:disabled { background: %(accent_off)s; border-color: %(outline)s; }
    QCheckBox:focus, QRadioButton:focus { color: %(link)s; }
    QRadioButton::indicator { width: 16px; height: 16px; border: 1px solid %(outline)s; border-radius: 9px;
                              background: %(field)s; }
    QRadioButton::indicator:checked { width: 8px; height: 8px; border: 5px solid %(accent)s; background: #ffffff; }
    QListWidget, QTreeWidget, QTableWidget, QPlainTextEdit, QTextBrowser {
        background: %(field)s; border: 1px solid %(border)s; border-radius: 8px; }
    QTreeWidget::item { padding: 4px 0; }
    QListWidget::item { padding: 3px 4px; }
    QTableWidget { gridline-color: %(border)s; }
    QHeaderView { background: transparent; border: none; }
    QHeaderView::section { background: %(surface)s; color: %(muted)s; border: none; font-weight: 600;
                           border-bottom: 1px solid %(border)s; padding: 6px 8px; }
    QListWidget#sidebar { background: transparent; border: none; outline: none; }
    QListWidget#sidebar::item { border-radius: 8px; padding: 9px 10px; color: %(muted)s; font-weight: 500; }
    QListWidget#sidebar::item:hover:enabled { background: %(hover)s; color: %(text)s; }
    QListWidget#sidebar::item:selected {
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 %(selected)s, stop:1 %(selected_end)s);
        border-left: 3px solid %(accent)s; color: %(text)s; font-weight: 700; }
    QListWidget#sidebar::item:disabled { color: %(disabled)s; }
    QProgressBar { background: %(field)s; border: 1px solid %(border)s; border-radius: 8px; text-align: center;
                   min-height: 18px; }
    QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 %(accent)s, stop:1 %(accent2)s);
                          border-radius: 7px; }
    QProgressBar#activity { min-height: 4px; max-height: 4px; border: none; border-radius: 2px; }
    QProgressBar#activity::chunk { border-radius: 2px; }
    QFrame[frameShape="4"] { background: %(border)s; border: none; max-height: 1px; }
    QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
    QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
    QScrollBar::handle { background: %(scroll)s; border-radius: 4px; }
    QScrollBar::handle:vertical { min-height: 32px; }
    QScrollBar::handle:horizontal { min-width: 32px; }
    QScrollBar::handle:hover { background: %(accent)s; }
    QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
    QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
    QScrollArea { border: none; background: transparent; }
    QScrollArea > QWidget > QWidget { background: transparent; }
    QToolTip { background: %(card)s; color: %(text)s; border: 1px solid %(border)s; padding: 5px 8px; border-radius: 6px; }
    """ % c
