"""Fenêtre « Doublons » : plusieurs dossiers, sélections en un clic."""
from pathlib import Path

import pytest

from conftest import write_binary_stl
from dracoconv.duplicates import DuplicateGroup, to_discard
from dracoconv.i18n import set_language, tr
from dracoconv.io.sniff import FileKind
from dracoconv.scan import FileEntry


@pytest.fixture(autouse=True)
def _french():
    set_language("fr")


def entry(path, size=100, mtime=0.0):
    kinds = {".stl": FileKind.STL, ".drc": FileKind.DRC, ".3mf": FileKind.THREEMF}
    return FileEntry(Path(path), kinds[Path(path).suffix], size, mtime)


def names(entries):
    return [e.path.name for e in entries]


STL, OLD, NEW = entry("m/a/a.stl", 900, 30), entry("m/a/ancien.drc", 100, 10), entry("m/long/chemin/b.drc", 120, 20)
GROUP = DuplicateGroup([STL, OLD, NEW], identical=False)


@pytest.mark.parametrize("rule, expected", [
    ("converted", ["a.stl"]),
    ("smallest", ["a.stl", "b.drc"]),
    ("newest", ["ancien.drc", "b.drc"]),
    ("shortest", ["ancien.drc", "b.drc"]),
])
def test_rules(rule, expected):
    assert names(to_discard(GROUP, rule)) == expected


def test_converted_needs_a_drc_in_the_group():
    assert to_discard(DuplicateGroup([STL, entry("b.stl")], identical=True), "converted") == []


def test_ties_always_keep_exactly_one():
    files = [entry("dossier/a.stl"), entry("a.stl"), entry("b.stl")]
    for rule in ("smallest", "newest", "shortest"):
        assert names(to_discard(DuplicateGroup(files, identical=True), rule)) == ["a.stl", "b.stl"]
        assert files[1] not in to_discard(DuplicateGroup(files, identical=True), rule)


def test_3mf_projects_are_never_selected_for_their_geometry_alone():
    """Un 3MF porte aussi plateaux, couleurs et réglages : même géométrie ne veut pas dire même fichier."""
    group = DuplicateGroup([entry("p.3mf", 900), entry("p.drc", 10)], identical=False)
    for rule in ("converted", "smallest", "newest", "shortest"):
        assert FileKind.THREEMF not in {e.kind for e in to_discard(group, rule)}
    copies = DuplicateGroup([entry("p.3mf"), entry("copies/p.3mf")], identical=True)
    assert names(to_discard(copies, "shortest")) == ["p.3mf"]


@pytest.fixture
def dialog(qtbot, tmp_path, sphere):
    from dracoconv.gui.duplicates_dialog import DuplicatesDialog

    for folder in ("un", "deux"):
        (tmp_path / folder).mkdir()
        write_binary_stl(tmp_path / folder / "a.stl", sphere)
    window = DuplicatesDialog([tmp_path / "un"], workers=1)
    qtbot.addWidget(window)
    return window


def search(qtbot, dialog):
    dialog.start()
    qtbot.waitUntil(lambda: dialog.report is not None, timeout=60_000)


def test_several_folders(qtbot, dialog, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path / "deux"))
    dialog.add_button.click()
    dialog.add_button.click()  # déjà présent : pas de second exemplaire
    assert dialog.roots == [tmp_path / "un", tmp_path / "deux"] and dialog.folders.count() == 2
    search(qtbot, dialog)
    assert len(dialog.report.groups) == 1
    dialog.folders.setCurrentRow(0)
    dialog.remove_button.click()
    assert dialog.roots == [tmp_path / "deux"]


def test_one_click_selection_in_the_window(qtbot, dialog, tmp_path):
    dialog.add_folder(tmp_path / "deux")
    assert not dialog.rule_buttons["smallest"].isEnabled()
    search(qtbot, dialog)
    dialog.rule_buttons["smallest"].click()
    assert len(dialog.checked()) == 1 and dialog._keeps_one_per_group()
    assert dialog.selection_label.text().startswith("1 ")
    head = dialog.tree.topLevelItem(0)
    assert tr("gui.dupes.badge.identical") in head.text(0) and not head.icon(0).isNull()
    assert head.child(0).text(3)  # date de modification
    dialog.uncheck_button.click()
    assert dialog.checked() == [] and dialog.selection_label.text() == ""
