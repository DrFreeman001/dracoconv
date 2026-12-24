"""Bandeau permanent : sens, profil, volume avant et après, lancement de la conversion."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout

from ..estimate import Projection
from ..i18n import format_number, format_size, get_language, tr
from ..scan import Inventory


class SummaryBar(QFrame):
    convert_requested = Signal()
    theme_toggle_requested = Signal()
    language_toggle_requested = Signal()

    def __init__(self, direction_combo: QComboBox, profile_combo: QComboBox, parent=None):
        """Les deux listes sont celles des étapes 1 et 2 : même contenu, et tout choix fait ici y est reporté."""
        super().__init__(parent)
        self.setObjectName("summaryBar")
        self._sources = {}
        self.direction_combo = self._mirror(direction_combo)
        self.profile_combo = self._mirror(profile_combo)
        self.direction_label, self.profile_label = QLabel(), QLabel()
        self.files_title, self.files_value = QLabel(), QLabel()
        self.size_title, self.size_value = QLabel(), QLabel()
        self.saved_title, self.saved_value = QLabel(), QLabel()
        self.theme_toggle_btn = QPushButton("◐")
        self.theme_toggle_btn.setObjectName("pillBtn")
        self.theme_toggle_btn.clicked.connect(self.theme_toggle_requested.emit)
        self.lang_toggle_btn = QPushButton("EN")
        self.lang_toggle_btn.setObjectName("pillBtn")
        self.lang_toggle_btn.clicked.connect(self.language_toggle_requested.emit)
        self.convert_button = QPushButton()
        self.convert_button.setObjectName("primary")
        self.convert_button.clicked.connect(self.convert_requested.emit)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(20)
        for title, value in ((self.direction_label, self.direction_combo), (self.profile_label, self.profile_combo),
                             (self.files_title, self.files_value), (self.size_title, self.size_value),
                             (self.saved_title, self.saved_value)):
            title.setObjectName("caption")
            column = QVBoxLayout()
            column.setSpacing(2)
            column.addWidget(title)
            column.addWidget(value, 1, Qt.AlignmentFlag.AlignVCenter)
            layout.addLayout(column)
            if isinstance(value, QLabel):
                value.setObjectName("savedFigure" if value is self.saved_value else "figure")
        layout.addStretch(1)
        layout.addWidget(self.theme_toggle_btn)
        layout.addWidget(self.lang_toggle_btn)
        layout.addWidget(self.convert_button)

    def _mirror(self, source: QComboBox) -> QComboBox:
        combo = QComboBox()
        combo.setModel(source.model())
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        combo.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        combo.setMaximumWidth(230)
        combo.activated.connect(source.setCurrentIndex)
        source.currentIndexChanged.connect(lambda _index: self.sync())
        self._sources[combo] = source
        return combo

    def sync(self) -> None:
        """Reprend les choix des étapes 1 et 2."""
        for combo, source in self._sources.items():
            combo.setCurrentIndex(source.currentIndex())

    def show_figures(self, inventory: Inventory | None, projection: Projection | None, scanning: bool) -> None:
        """Projection vide : sens « Décode », où la taille finale n'est pas estimée."""
        if inventory is None:
            self.files_value.setText(tr("gui.bar.scanning") if scanning else tr("gui.bar.nothing"))
            self.size_value.setText("—")
            self.saved_value.setText("—")
            return
        self.files_value.setText(format_number(inventory.count(), 0))
        if projection is None:
            self.size_value.setText(format_size(inventory.total_bytes()))
            self.saved_value.setText("—")
            return
        self.size_value.setText(f"{format_size(projection.current_bytes)} → {format_size(projection.projected_bytes)}")
        self.saved_value.setText(f"{format_size(projection.saved_bytes)} ({format_number(projection.saved_pct, 0)} %)")

    def retranslate(self) -> None:
        self.direction_label.setText(tr("gui.bar.direction"))
        self.profile_label.setText(tr("gui.settings.profile"))
        self.files_title.setText(tr("gui.bar.files"))
        self.size_title.setText(tr("gui.bar.size"))
        self.saved_title.setText(tr("gui.bar.saved"))
        self.saved_title.setToolTip(tr("gui.bar.saved.tip"))
        self.saved_value.setToolTip(tr("gui.bar.saved.tip"))
        self.lang_toggle_btn.setText("EN" if get_language() == "fr" else "FR")
        self.lang_toggle_btn.setToolTip("Switch to English" if get_language() == "fr" else "Passer en français")
        self.theme_toggle_btn.setToolTip(tr("gui.menu.theme"))
        self.convert_button.setText(tr("gui.bar.convert"))
