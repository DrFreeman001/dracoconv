"""Application-wide colour themes, including the native system preference."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

THEMES = ('system', 'light', 'dark')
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
        'Window': '#24272d' if dark else '#f3f4f6',
        'WindowText': '#f1f3f5' if dark else '#20242a',
        'Base': '#191c21' if dark else '#ffffff',
        'AlternateBase': '#2e333b' if dark else '#e9edf2',
        'Text': '#f1f3f5' if dark else '#20242a',
        'Button': '#353b45' if dark else '#e4e8ee',
        'ButtonText': '#f1f3f5' if dark else '#20242a',
        'ToolTipBase': '#353b45' if dark else '#ffffff',
        'ToolTipText': '#f1f3f5' if dark else '#20242a',
        'Highlight': '#367bc1', 'HighlightedText': '#ffffff',
        'Link': '#86bfff' if dark else '#1558a6',
        'PlaceholderText': '#a5acb7' if dark else '#626b78',
    }
    for role, value in colors.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
    for role in ('Text', 'WindowText', 'ButtonText'):
        palette.setColor(QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, role), QColor('#89919e' if dark else '#747d89'))
    app.setPalette(palette)
