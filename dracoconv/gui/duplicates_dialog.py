"""Fenêtre « Doublons » : recherche, liste par groupe, corbeille des fichiers cochés après confirmation."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QListWidget, QMessageBox, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from ..duplicates import RULES, DuplicateGroup, is_archive_member_path, to_discard
from ..i18n import format_size, get_language, tr
from ..io.paths import long_path
from .explorer import reveal
from .theme import badge, status_color
from .workers import Worker

_PATH_ROLE = Qt.ItemDataRole.UserRole
_ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1  # [rang du groupe, rang du fichier] dans le rapport


def _date_text(mtime: float) -> str:
    try:
        when = datetime.fromtimestamp(mtime)
    except (OSError, OverflowError, ValueError):  # date absurde inscrite dans le système de fichiers
        return ""
    return when.strftime("%d/%m/%Y %H:%M" if get_language() == "fr" else "%Y-%m-%d %H:%M")


def _size_on_disk(path: Path) -> int:
    """Taille actuelle, chemins de plus de 260 caractères compris ; 0 si le fichier a disparu."""
    try:
        return os.stat(long_path(path)).st_size
    except OSError:
        return 0


def search(roots: list[Path], workers: int, include_zips: bool = False, on_progress=None, stop=None):
    """Recense puis compare (exécuté hors du fil de l'interface)."""
    from ..duplicates import KINDS, find_duplicates
    from ..io.sniff import FileKind
    from ..scan import ScanOptions, scan

    if on_progress is not None:
        on_progress(-1, 0)
    inventory = scan(roots, ScanOptions(kinds=frozenset(KINDS | {FileKind.ZIP}), look_inside_zips=False), stop=stop)
    return find_duplicates(
        inventory.entries, workers=workers, on_progress=on_progress, stop=stop, include_zips=include_zips
    )


class DuplicatesDialog(QDialog):
    def __init__(self, roots: list[Path], workers: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("gui.dupes.title"))
        self.resize(1100, 700)
        self.roots = list(roots)
        self.workers = workers
        self.report = None
        self._worker: Worker | None = None

        intro = QLabel(tr("gui.dupes.intro"))
        intro.setWordWrap(True)
        self.folders_label = QLabel()
        self.folders = QListWidget()
        self.folders.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.folders.setMaximumHeight(84)
        self.add_button = QPushButton(tr("gui.dupes.add"))
        self.remove_button = QPushButton(tr("gui.dupes.remove"))
        self.start_button = QPushButton(tr("gui.dupes.start"))
        self.stop_button = QPushButton(tr("gui.dupes.stop"))
        folder_buttons, run_buttons = QVBoxLayout(), QVBoxLayout()
        for column, buttons in ((folder_buttons, (self.add_button, self.remove_button)),
                                (run_buttons, (self.start_button, self.stop_button))):
            for button in buttons:
                column.addWidget(button)
            column.addStretch(1)
        top = QHBoxLayout()
        top.addWidget(self.folders, 1)
        top.addLayout(folder_buttons)
        top.addLayout(run_buttons)
        self.include_zips_box = QCheckBox(tr("gui.dupes.include_zips"))
        self.include_zips_box.setChecked(False)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels([tr("gui.dupes.col.file"), tr("gui.dupes.col.size"), tr("gui.dupes.col.folder"),
                                   tr("gui.dupes.col.date")])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tree.itemDoubleClicked.connect(lambda item, _col: self._show(item))

        # Sélections toutes faites : elles remplacent les coches, et laissent toujours un fichier par groupe.
        self.rule_buttons = {rule: QPushButton(tr("gui.dupes.rule." + rule)) for rule in RULES}
        self.uncheck_button = QPushButton(tr("gui.dupes.uncheck"))
        self.selection_label = QLabel()
        rules = QHBoxLayout()
        rules.addWidget(QLabel(tr("gui.dupes.rules")))
        for rule, button in self.rule_buttons.items():
            button.setToolTip(tr("gui.dupes.rule." + rule + ".tip"))
            button.clicked.connect(lambda _checked=False, rule=rule: self.select(rule))
            rules.addWidget(button)
        rules.addWidget(self.uncheck_button)
        rules.addStretch(1)

        self.open_button = QPushButton(tr("gui.dupes.open"))
        self.trash_button = QPushButton(tr("gui.dupes.trash"))
        self.export_button = QPushButton(tr("gui.dupes.export"))
        close = QPushButton(tr("gui.dupes.close"))
        bottom = QHBoxLayout()
        for button in (self.open_button, self.export_button):
            bottom.addWidget(button)
        bottom.addStretch(1)
        bottom.addWidget(self.selection_label)
        bottom.addWidget(self.trash_button)
        bottom.addWidget(close)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.folders_label)
        layout.addLayout(top)
        layout.addWidget(self.include_zips_box)
        layout.addWidget(self.status_label)
        layout.addLayout(rules)
        layout.addWidget(self.tree, 1)
        layout.addLayout(bottom)

        self.add_button.clicked.connect(self._choose)
        self.remove_button.clicked.connect(self._remove_folders)
        self.folders.itemSelectionChanged.connect(self._refresh)
        self.uncheck_button.clicked.connect(lambda: self.select(None))
        self.tree.itemChanged.connect(lambda *_: self._show_selection())
        self.start_button.clicked.connect(self.start)
        self.stop_button.clicked.connect(self._stop)
        self.open_button.clicked.connect(lambda: self._show(self.tree.currentItem()))
        self.trash_button.clicked.connect(self.trash_checked)
        self.export_button.clicked.connect(self._export)
        close.clicked.connect(self.close)
        self.folders.addItems([str(path) for path in self.roots])
        self._refresh()

    # -- recherche -------------------------------------------------------------------------------

    def _refresh(self) -> None:
        running = self._worker is not None
        self.folders_label.setText(tr("gui.dupes.folders") if self.roots else tr("gui.dupes.no_folder"))
        self.start_button.setEnabled(bool(self.roots) and not running)
        self.add_button.setEnabled(not running)
        self.remove_button.setEnabled(not running and bool(self.folders.selectedItems()))
        self.stop_button.setEnabled(running)
        has_groups = bool(self.report and self.report.groups)
        self.trash_button.setEnabled(has_groups and not running)
        self.export_button.setEnabled(has_groups and not running)
        self.open_button.setEnabled(has_groups)
        for button in (*self.rule_buttons.values(), self.uncheck_button):
            button.setEnabled(has_groups and not running)
        self._show_selection()

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("gui.dupes.add"))
        if folder:
            self.add_folder(Path(folder))

    def add_folder(self, path: Path) -> None:
        if path not in self.roots:
            self.roots.append(path)
            self.folders.addItem(str(path))
        self._refresh()

    def _remove_folders(self) -> None:
        for item in self.folders.selectedItems():
            row = self.folders.row(item)
            del self.roots[row]
            self.folders.takeItem(row)
        self._refresh()

    def start(self) -> None:
        if self._worker is not None or not self.roots:
            return
        self.tree.clear()
        self.report = None
        self._worker = Worker(
            search, list(self.roots), self.workers, self.include_zips_box.isChecked(),
            progress_arg="on_progress", stop_arg="stop", parent=self,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()
        self._refresh()

    def _stop(self) -> None:
        if self._worker is not None:
            self._worker.request_stop()

    def _on_progress(self, values) -> None:
        done, total = values
        self.status_label.setText(tr("gui.dupes.scanning") if done < 0 else
                                  tr("gui.dupes.reading", done=done, total=total))

    def _on_failed(self, message: str) -> None:
        self._worker = None
        self.status_label.setText(message)
        self._refresh()

    def _on_finished(self, report) -> None:
        self._worker = None
        self.report = report
        self._fill()
        self._refresh()

    def _fill(self) -> None:
        report = self.report
        self.tree.blockSignals(True)
        self.tree.clear()
        lines = [tr("gui.dupes.summary", files=report.examined, groups=len(report.groups),
                    size=format_size(report.recoverable)) if report.groups
                 else tr("gui.dupes.none", files=report.examined)]
        if report.failed:
            lines.append(tr("gui.dupes.failed", n=len(report.failed)))
        if report.skipped_zips:
            lines.append(tr("gui.dupes.zips", n=report.skipped_zips))
        self.status_label.setText(" ".join(lines))
        for number, group in enumerate(report.groups, 1):
            kind = tr("gui.dupes.badge.identical" if group.identical else "gui.dupes.badge.same_model")
            status = "done" if group.identical else "action"
            head = QTreeWidgetItem([tr("gui.dupes.group", n=number, kind=kind, count=len(group.files),
                                       size=format_size(group.recoverable)), "", "", ""])
            head.setIcon(0, badge(status, "=" if group.identical else "≈", 18))
            head.setForeground(0, status_color(status))
            head.setToolTip(0, tr("gui.dupes.badge.identical.tip" if group.identical
                                  else "gui.dupes.badge.same_model.tip"))
            head.setFirstColumnSpanned(True)
            for index, entry in enumerate(group.files):
                child = QTreeWidgetItem([entry.path.name, format_size(entry.size), self._folder_text(entry.path),
                                         _date_text(entry.mtime)])
                child.setData(0, _ENTRY_ROLE, [number - 1, index])
                child.setToolTip(2, str(entry.path.parent))
                child.setData(0, _PATH_ROLE, str(entry.path))
                child.setCheckState(0, Qt.CheckState.Unchecked)
                child.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                head.addChild(child)
            self.tree.addTopLevelItem(head)
            head.setExpanded(True)
            head.setFirstColumnSpanned(True)
        self.tree.blockSignals(False)

    def _folder_text(self, path: Path) -> str:
        """Dossier du fichier vu depuis le dossier examiné (« Modèles 3D\\Figurines ») ; chemin complet sinon."""
        parent = path.parent
        for root in self.roots:
            try:
                relative = parent.relative_to(root)
            except ValueError:
                continue
            name = root.name or str(root)
            return name if str(relative) == "." else str(Path(name) / relative)
        return str(parent)

    # -- actions ---------------------------------------------------------------------------------

    def _show(self, item) -> None:
        path = item.data(0, _PATH_ROLE) if item is not None else None
        if path is None and item is not None and item.childCount():
            path = item.child(0).data(0, _PATH_ROLE)
        if path:
            reveal(path)

    def select(self, rule: str | None) -> None:
        """Remplace les coches par celles de ``rule`` ; aucune si None."""
        self.tree.blockSignals(True)
        for g in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(g)
            children = [head.child(c) for c in range(head.childCount())]
            entries = [self._entry(child) for child in children]
            # Seulement les fichiers encore là : une partie a pu partir à la corbeille.
            identical = self.report.groups[children[0].data(0, _ENTRY_ROLE)[0]].identical
            discard = to_discard(DuplicateGroup(entries, identical), rule) if rule else []
            for child, entry in zip(children, entries):
                chosen = any(entry is e for e in discard)
                child.setCheckState(0, Qt.CheckState.Checked if chosen else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self.tree.viewport().update()
        self._show_selection()

    def _entry(self, child: QTreeWidgetItem):
        group, index = child.data(0, _ENTRY_ROLE)
        return self.report.groups[group].files[index]

    def _show_selection(self) -> None:
        """Nombre de fichiers cochés et place qu'ils prennent, à côté du bouton de la corbeille."""
        chosen = [self._entry(child) for child, _ in self.checked()] if self.report else []
        self.selection_label.setText(
            tr("gui.dupes.selection", n=len(chosen), size=format_size(sum(e.size for e in chosen))) if chosen else "")

    def checked(self) -> list[tuple[QTreeWidgetItem, Path]]:
        found = []
        for g in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(g)
            for c in range(head.childCount()):
                child = head.child(c)
                if child.checkState(0) == Qt.CheckState.Checked:
                    found.append((child, Path(child.data(0, _PATH_ROLE))))
        return found

    def _keeps_one_per_group(self) -> bool:
        for g in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(g)
            states = [head.child(c).checkState(0) for c in range(head.childCount())]
            if states and all(s == Qt.CheckState.Checked for s in states):
                return False
        return True

    def trash_checked(self, confirm: bool = True) -> int:
        """Envoie les fichiers cochés à la corbeille ; rend le nombre de fichiers envoyés."""
        from send2trash import send2trash

        from ..batch import recycle_bin_available

        chosen = self.checked()
        if not chosen:
            return 0
        if not self._keeps_one_per_group():
            QMessageBox.warning(self, tr("gui.dupes.title"), tr("gui.dupes.keep_one"))
            return 0
        size = sum(_size_on_disk(p) for _, p in chosen)
        if confirm and QMessageBox.question(
                self, tr("gui.dupes.title"), tr("gui.dupes.confirm", n=len(chosen), size=format_size(size)),
        ) != QMessageBox.StandardButton.Yes:
            return 0
        moved, no_bin = 0, 0
        for item, path in chosen:
            if is_archive_member_path(path) or not recycle_bin_available(path):
                no_bin += 1
                continue
            try:
                send2trash(str(path))
            except OSError:
                continue
            moved += 1
            head = item.parent()
            head.removeChild(item)
            if head.childCount() < 2:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(head))
        message = tr("gui.dupes.trashed", n=moved)
        if no_bin:
            message += " " + tr("gui.dupes.no_bin", n=no_bin)
        self._show_selection()
        self.status_label.setText(message)
        return moved

    def _export(self) -> None:
        from ..duplicates import write_csv

        path, _ = QFileDialog.getSaveFileName(self, tr("gui.dupes.export"), "doublons.csv", "CSV (*.csv)")
        if path and self.report is not None:
            write_csv(self.report, Path(path))

    def closeEvent(self, event) -> None:  # noqa: N802 - API Qt
        if self._worker is not None:
            self._worker.request_stop()
            self._worker.wait()
        super().closeEvent(event)
