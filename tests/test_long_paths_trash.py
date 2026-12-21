"""Corbeille et chemins de plus de 260 caractères (BUG-DC-08).

L'API de la corbeille n'accepte pas ces chemins de façon sûre : un fichier « recyclé » ainsi peut être effacé
pour de bon. Le fichier doit donc rester en place, et l'utilisateur en être averti.
"""
import os
from pathlib import Path

import pytest

from conftest import write_binary_stl
from dracoconv import batch
from dracoconv.i18n import set_language, tr
from dracoconv.io.paths import long_path

pytestmark = pytest.mark.skipif(os.name != "nt", reason="limite propre à Windows")


@pytest.fixture
def deep(tmp_path, sphere):
    folder = tmp_path
    while len(str(folder)) < 280:
        folder = folder / ("dossier-" + "x" * 40)
    os.makedirs(long_path(folder))
    for name in ("a.stl", "b.stl"):
        write_binary_stl(Path(long_path(folder / name)), sphere)
    return folder


@pytest.fixture
def trash(monkeypatch):
    sent = []
    monkeypatch.setattr("send2trash.send2trash", lambda path: sent.append(path))
    monkeypatch.setattr(batch, "send2trash", lambda path: sent.append(path))
    return sent


def test_too_long_a_path_is_never_recycled(deep):
    assert not batch.recycle_bin_available(deep / "a.stl")


def test_replace_keeps_the_original_when_its_path_is_too_long(deep, tmp_path, trash):
    from dracoconv.scan import scan
    from dracoconv.settings import EncodeSettings

    options = batch.BatchOptions(originals="replace", confirm_replace=True, workers=1)
    journal = batch.Journal(tmp_path / "j.sqlite")
    try:
        items = batch.build_plan(scan([deep]), [deep], EncodeSettings(), options)
        journal.add_plan(items, EncodeSettings(), options)
        assert batch.run(journal, EncodeSettings(), options)["done"] == 2
        assert {row["note"] for row in journal.rows()} == {"recycle_unavailable"}
    finally:
        journal.close()
    assert trash == [] and os.path.exists(long_path(deep / "a.stl"))


def test_duplicates_leave_long_paths_and_say_so(qtbot, deep, trash, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    from dracoconv.gui.duplicates_dialog import DuplicatesDialog
    from dracoconv.i18n import format_size

    set_language("fr")
    dialog = DuplicatesDialog([deep], workers=1)
    qtbot.addWidget(dialog)
    dialog.start()
    qtbot.waitUntil(lambda: dialog.report is not None, timeout=60_000)
    item = dialog.tree.topLevelItem(0).child(0)
    item.setCheckState(0, Qt.CheckState.Checked)
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *args: asked.append(args[2]) or QMessageBox.StandardButton.Yes)
    assert dialog.trash_checked() == 0 and trash == []
    assert format_size(os.path.getsize(long_path(deep / "a.stl"))) in asked[0]
    assert tr("gui.dupes.no_bin", n=1) in dialog.status_label.text()
