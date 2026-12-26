"""Étape 5 : résultats du lot, filtres, export, relance des échecs."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ...batch import BatchOptions, Journal
from ...config import data_dir
from ...i18n import format_size, get_language, reason_text, tr
from ...io.paths import long_path
from ...polyvault_bridge import open_in_polyvault
from ..explorer import reveal
from ..tables import paths_first

_FILTERS = (None, "done", "skipped", "failed", "pending")
_MAX_ROWS = 2000
_MAX_JOURNALS = 200


def _journal_title(path: Path) -> str:
    """« 21/12/2026 23:04 — vers Draco », d'après le nom donné au journal ; ce nom sinon."""
    parts = path.stem.split("-")
    try:
        when = datetime.strptime("-".join(parts[:2]), "%Y%m%d-%H%M%S")
    except ValueError:
        return path.stem
    text = when.strftime("%d/%m/%Y %H:%M:%S" if get_language() == "fr" else "%Y-%m-%d %H:%M:%S")
    return f"{text} — {tr('gui.source.' + parts[-1])}" if parts[-1] in ("encode", "decode") else text


class JournalPage(QWidget):
    retry_requested = Signal(object)  # chemin du journal affiché

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.path: Path | None = None  # journal affiché ; ouvert seulement le temps de le lire
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self._running = False
        self.journal_label = QLabel()
        self.journal_combo = QComboBox()
        self.filter_label = QLabel()
        self.filter_combo = QComboBox()
        for state in _FILTERS:
            self.filter_combo.addItem("", state)
        self.open_polyvault_button = QPushButton()
        self.export_button = QPushButton()
        self.retry_failed_button = QPushButton()
        top = QHBoxLayout()
        top.addWidget(self.journal_label)
        top.addWidget(self.journal_combo, 1)
        for widget in (self.filter_label, self.filter_combo):
            top.addWidget(widget)
        top.addWidget(self.open_polyvault_button)
        top.addWidget(self.retry_failed_button)
        top.addWidget(self.export_button)
        self.table = QTableWidget(0, 6)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        paths_first(self.table, path_columns=2)
        self.table.verticalHeader().hide()
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.table, 1)
        self.filter_combo.currentIndexChanged.connect(lambda *_: self._fill())
        self.open_polyvault_button.clicked.connect(self._open_in_polyvault)
        self.export_button.clicked.connect(self._ask_export)
        self.retry_failed_button.clicked.connect(lambda: self.retry_requested.emit(self.path))
        self.journal_combo.currentIndexChanged.connect(self._journal_chosen)
        self.table.cellDoubleClicked.connect(self._reveal)
        self.retranslate()

    def load(self, source: Path | Journal | None) -> None:
        self.path = source.path if isinstance(source, Journal) else source
        self._fill_list()
        self._fill()

    def refresh_list(self) -> None:
        """Relit les journaux du disque ; sans journal affiché, ouvre le plus récent."""
        shown = self.path
        self._fill_list()
        if self.path is None and self.journal_combo.count():
            self.path = self.journal_combo.itemData(0)
        if self.path != shown:
            self._fill()

    def set_running(self, running: bool) -> None:
        """Pendant un lot, son journal est en cours d'écriture : pas de relance."""
        self._running = running
        self._fill()

    def batch_options(self) -> BatchOptions | None:
        with self._opened() as journal:
            return journal.options() if journal is not None else None

    def _fill_list(self) -> None:
        paths = sorted((data_dir() / "journals").glob("*.sqlite"), key=lambda p: p.name, reverse=True)[:_MAX_JOURNALS]
        if self.path is not None and self.path not in paths:
            paths.insert(0, self.path)
        self.journal_combo.blockSignals(True)
        self.journal_combo.clear()
        for path in paths:
            self.journal_combo.addItem(_journal_title(path), path)
        self.journal_combo.setCurrentIndex(paths.index(self.path) if self.path in paths else (0 if paths else -1))
        self.journal_combo.setEnabled(bool(paths))
        self.journal_combo.blockSignals(False)

    def _journal_chosen(self, index: int) -> None:
        self.path = self.journal_combo.itemData(index)
        self._fill()

    def _reveal(self, row: int, column: int) -> None:
        """Montre le fichier de la ligne : le produit dans sa colonne, sinon la source ; l'autre s'il a disparu."""
        source, product = (self.table.item(row, c).text() for c in (0, 1))
        wanted = (product, source) if column == 1 else (source, product)
        found = next((p for p in wanted if p and os.path.exists(long_path(Path(p)))), None)
        if found:
            reveal(found)

    def selected_polyvault_target(self) -> Path | None:
        """Retourne le .drc sélectionné (ou le dossier de sortie du lot) pour PolyVault 3D."""
        selected = self.table.selectedItems()
        if selected:
            row = selected[0].row()
            for col in (1, 0):
                item = self.table.item(row, col)
                text = item.text() if item is not None else ""
                if text and os.path.exists(long_path(Path(text))):
                    return Path(text)
        for col in (1, 0):
            existing: list[Path] = []
            for row in range(self.table.rowCount()):
                item = self.table.item(row, col)
                text = item.text() if item is not None else ""
                if text and os.path.exists(long_path(Path(text))):
                    existing.append(Path(text))
            if len(existing) == 1:
                return existing[0]
            if len(existing) > 1:
                try:
                    return Path(os.path.commonpath([str(p.parent) for p in existing]))
                except ValueError:
                    return existing[0].parent
        return None

    def _open_in_polyvault(self) -> dict[str, object]:
        target = self.selected_polyvault_target()
        return open_in_polyvault([target] if target is not None else [])

    def export_to(self, path: Path) -> None:
        with self._opened() as journal:
            if journal is not None:
                journal.export_csv(Path(path))

    @contextmanager
    def _opened(self):
        """Journal affiché, refermé aussitôt lu ; None s'il n'y en a pas."""
        if self.path is None or not self.path.exists():
            yield None
            return
        journal = Journal(self.path)
        try:
            yield journal
        finally:
            journal.close()

    def _ask_export(self) -> None:
        name, _ = QFileDialog.getSaveFileName(self, tr("gui.journal.export"), "journal.csv", "CSV (*.csv)")
        if name:
            self.export_to(Path(name))

    def _fill(self) -> None:
        self.table.setRowCount(0)
        try:
            with self._opened() as journal:
                self._show(journal)
        except (sqlite3.Error, ValueError):  # fichier abîmé, ou écrit par une version trop différente
            self.table.setRowCount(0)
            self.summary_label.setText(tr("gui.journal.unreadable"))
            self.open_polyvault_button.setEnabled(False)
            self.export_button.setEnabled(False)
            self.retry_failed_button.setEnabled(False)

    def _show(self, journal: Journal | None) -> None:
        self.export_button.setEnabled(journal is not None)
        if journal is None:
            self.summary_label.setText(tr("gui.journal.empty"))
            self.open_polyvault_button.setEnabled(False)
            self.retry_failed_button.setEnabled(False)
            return
        summary = journal.summary()
        self.summary_label.setText(tr(
            "gui.journal.summary", done=summary["done"], skipped=summary["skipped"], failed=summary["failed"],
            pending=summary["pending"], before=format_size(summary["bytes_before"]),
            after=format_size(summary["bytes_after"])))
        self.retry_failed_button.setEnabled(summary["failed"] > 0 and not self._running)
        for record in journal.rows(self.filter_combo.currentData())[:_MAX_ROWS]:
            reason = record["reason"] or record["note"]
            after = format_size(record["size_after"]) if record["size_after"] is not None else ""
            values = (record["src"], record["dst"] if record["state"] == "done" else "",
                      tr("state." + record["state"]), reason_text(reason) if reason else "",
                      format_size(record["size_before"] or 0), after)
            row = self.table.rowCount()
            self.table.insertRow(row)
            for column, text in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.open_polyvault_button.setEnabled(self.table.rowCount() > 0)

    def retranslate(self) -> None:
        self.journal_label.setText(tr("gui.journal.batch"))
        self._fill_list()
        self.table.setToolTip(tr("gui.journal.reveal_hint"))
        self.filter_label.setText(tr("gui.journal.filter"))
        self.filter_combo.setItemText(0, tr("gui.journal.all"))
        for index, state in enumerate(_FILTERS[1:], start=1):
            self.filter_combo.setItemText(index, tr("state." + state))
        self.open_polyvault_button.setText(tr("gui.journal.open_polyvault"))
        self.export_button.setText(tr("gui.journal.export"))
        self.retry_failed_button.setText(tr("gui.journal.retry"))
        self.table.setHorizontalHeaderLabels([
            tr("gui.convert.col.source"), tr("gui.convert.col.destination"), tr("gui.journal.col.state"),
            tr("gui.journal.col.reason"), tr("gui.journal.col.before"), tr("gui.journal.col.after")])
        self._fill()
