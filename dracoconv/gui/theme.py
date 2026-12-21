"""Application-wide colour themes, including the native system preference."""
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QAbstractSpinBox, QApplication

THEMES = ('system', 'light', 'dark')
_ACCENT = '#2f74bd'
#: Couleurs d'état (clair, sombre) : pastilles des étapes, avertissements, sortes de doublons.
_STATUS = {
    'done': ('#0f7b3f', '#4cc38a'), 'action': ('#b45309', '#efb45e'), 'error': ('#c42b1c', '#ff8a80'),
    'running': ('#1f6fc4', '#6cb2ff'), 'idle': ('#7a828e', '#8b93a0'), 'locked': ('#b9c0ca', '#525a66'),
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
        painter.setPen(QColor('#14171b' if is_dark() and status != 'locked' else '#ffffff'))
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    icon = QIcon(pixmap)
    icon.addPixmap(pixmap, QIcon.Mode.Selected)  # sans la teinte que Qt pose sur la ligne choisie
    return icon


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
        'Window': '#202328' if dark else '#f3f4f6',
        'WindowText': '#f1f3f5' if dark else '#20242a',
        'Base': '#191c21' if dark else '#ffffff',
        'AlternateBase': '#2e333b' if dark else '#e9edf2',
        'Text': '#f1f3f5' if dark else '#20242a',
        'Button': '#353b45' if dark else '#e4e8ee',
        'ButtonText': '#f1f3f5' if dark else '#20242a',
        'ToolTipBase': '#353b45' if dark else '#ffffff',
        'ToolTipText': '#f1f3f5' if dark else '#20242a',
        'Highlight': _ACCENT, 'HighlightedText': '#ffffff',
        'Link': '#86bfff' if dark else '#1558a6',
        'PlaceholderText': '#a5acb7' if dark else '#626b78',
    }
    for role, value in colors.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
    for role in ('Text', 'WindowText', 'ButtonText'):
        palette.setColor(QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, role), QColor('#89919e' if dark else '#747d89'))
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
    """Bords fins, coins de 8 px et espacement ; les couleurs de fond et de texte viennent de la palette."""
    c = {
        'card': '#2a2e35' if dark else '#ffffff', 'border': '#3b414b' if dark else '#d9dde3',
        'button': '#353b45' if dark else '#ffffff', 'hover': '#3f4652' if dark else '#eef2f7',
        'pressed': '#2e333b' if dark else '#e2e8f0', 'muted': '#a5acb7' if dark else '#5d6673',
        'disabled': '#747c88' if dark else '#8a929d', 'selected': '#2f4663' if dark else '#dce9f8',
        'text': '#f1f3f5' if dark else '#20242a', 'accent': _ACCENT, 'link': '#86bfff' if dark else '#1558a6', 'accent_hover': '#4389d1',
        'assets': (Path(__file__).parent / 'assets').as_posix(), 'arrow': 'light' if dark else 'dark',
        'outline': '#7d8693' if dark else '#8a929d', 'scroll': '#4d5562' if dark else '#c3c9d2',
        'accent_off': '#3a4350' if dark else '#cfd6df', 'field': '#191c21' if dark else '#ffffff',
    }
    return """
    QGroupBox { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px;
                margin-top: 24px; padding: 0; font-weight: 600; }
    QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 4px; padding: 0 2px 4px 2px; }
    QFrame#summaryBar { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px; }
    QLabel#caption { color: %(muted)s; font-size: 8.5pt; }
    QLabel#figure { font-size: 12pt; font-weight: 600; }
    QPushButton { background: %(button)s; border: 1px solid %(border)s; border-radius: 8px; padding: 6px 14px; }
    QPushButton:hover { background: %(hover)s; }
    QPushButton:pressed { background: %(pressed)s; }
    QPushButton:focus { border-color: %(accent)s; }
    QPushButton:disabled { color: %(disabled)s; background: transparent; }
    QPushButton#primary { background: %(accent)s; border-color: %(accent)s; color: #ffffff; font-weight: 600;
                          padding: 8px 20px; }
    QPushButton#primary:hover { background: %(accent_hover)s; }
    QPushButton#primary:focus { border: 2px solid %(text)s; padding: 7px 19px; }
    QPushButton#primary:disabled { background: %(accent_off)s; border-color: %(accent_off)s; color: %(disabled)s; }
    QLineEdit { background: %(field)s; border: 1px solid %(border)s; border-radius: 8px; padding: 5px 8px; }
    QLineEdit:focus { border-color: %(accent)s; }
    QComboBox { background: %(button)s; border: 1px solid %(border)s; border-radius: 8px; padding: 5px 10px;
                min-height: 18px; }
    QComboBox:hover { background: %(hover)s; }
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
    QHeaderView::section { background: %(card)s; color: %(muted)s; border: none;
                           border-bottom: 1px solid %(border)s; padding: 6px 8px; }
    QListWidget#sidebar { background: transparent; border: none; outline: none; }
    QListWidget#sidebar::item { border-radius: 8px; padding: 10px 8px; color: %(text)s; }
    QListWidget#sidebar::item:hover:enabled { background: %(hover)s; }
    QListWidget#sidebar::item:selected { background: %(selected)s; }
    QListWidget#sidebar::item:disabled { color: %(disabled)s; }
    QProgressBar { background: %(field)s; border: 1px solid %(border)s; border-radius: 8px; text-align: center;
                   min-height: 18px; }
    QProgressBar::chunk { background: %(accent)s; border-radius: 7px; }
    QProgressBar#activity { min-height: 4px; max-height: 4px; border: none; border-radius: 2px; }
    QProgressBar#activity::chunk { border-radius: 2px; }
    QFrame[frameShape="4"] { background: %(border)s; border: none; max-height: 1px; }
    QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
    QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
    QScrollBar::handle { background: %(scroll)s; border-radius: 4px; }
    QScrollBar::handle:vertical { min-height: 32px; }
    QScrollBar::handle:horizontal { min-width: 32px; }
    QScrollBar::handle:hover { background: %(outline)s; }
    QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
    QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
    QScrollArea { border: none; background: transparent; }
    QScrollArea > QWidget > QWidget { background: transparent; }
    QToolTip { border: 1px solid %(border)s; padding: 4px; }
    """ % c
