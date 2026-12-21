"""Dessine les signes des cases, listes et compteurs (dracoconv/gui/assets/*.png), que la feuille de style utilise.

Usage : QT_QPA_PLATFORM=offscreen python tools/ui_assets.py
"""
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen

OUT = Path(__file__).resolve().parents[1] / "dracoconv" / "gui" / "assets"
SIZE = 48
SHAPES = {
    "check": [(11, 25), (20, 34), (37, 14)],
    "down": [(12, 18), (24, 30), (36, 18)],
    "up": [(12, 30), (24, 18), (36, 30)],
}
COLORS = {"white": "#ffffff", "dark": "#4a525e", "light": "#c3c9d2"}


def main() -> None:
    QGuiApplication([])
    OUT.mkdir(parents=True, exist_ok=True)
    for shape, colors in (("check", ["white"]), ("down", ["dark", "light"]), ("up", ["dark", "light"])):
        for color in colors:
            image = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(COLORS[color]), 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline([QPointF(x, y) for x, y in SHAPES[shape]])
            painter.end()
            image.save(str(OUT / f"{shape}-{color}.png"))


if __name__ == "__main__":
    main()
