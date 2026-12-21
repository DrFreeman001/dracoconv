"""Journaux des lots : aucun fichier laissé ouvert, historique, relance (BUG-DC-06)."""
import os

import pytest

from conftest import write_binary_stl
from conftest import write_binary_stl
from dracoconv.gui.main_window import MainWindow
from dracoconv.config import data_dir
from dracoconv.i18n import set_language, tr


@pytest.fixture(autouse=True)
def _french():
    set_language("fr")
    yield
    set_language("fr")


@pytest.fixture
def window(qtbot):
    w = MainWindow()
    qtbot.addWidget(w)
    w.convert_page.workers_spin.setValue(1)
    return w


def convert(qtbot, window, folder):
    with qtbot.waitSignal(window.source_page.scanned, timeout=20_000):
        window.source_page.add_root(folder)
    with qtbot.waitSignal(window.convert_page.finished, timeout=120_000) as done:
        window.convert_page.start()
    return done.args[0]


def journals():
    return sorted((data_dir() / "journals").glob("*.sqlite"))


def assert_free(paths):
    """Windows refuse de renommer un fichier encore ouvert."""
    assert paths
    for path in paths:
        moved = path.with_suffix(".libre")
        os.rename(path, moved)
        os.rename(moved, path)


def test_journal_is_released_after_each_batch(qtbot, window, model_tree):
    convert(qtbot, window, model_tree)
    assert window.journal_page.table.rowCount() == 5
    assert_free(journals())
    window.journal_page.filter_combo.setCurrentIndex(1)
    assert window.journal_page.table.rowCount() == 5
    assert_free(journals())


def test_journal_is_released_when_the_window_closes_during_a_batch(qtbot, window, model_tree):
    with qtbot.waitSignal(window.source_page.scanned, timeout=20_000):
        window.source_page.add_root(model_tree)
    window.convert_page.start()
    window.close()
    assert_free(journals())


def test_journal_is_released_after_an_error(qtbot, window, model_tree, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("panne")

    monkeypatch.setattr("dracoconv.gui.pages.convert.run", fail)
    with qtbot.waitSignal(window.source_page.scanned, timeout=20_000):
        window.source_page.add_root(model_tree)
    window.convert_page.start()
    qtbot.waitUntil(lambda: not window.convert_page.running(), timeout=10_000)
    assert_free(journals())


def test_previous_journals_can_be_reopened(qtbot, window, model_tree, tmp_path, sphere):
    first = convert(qtbot, window, model_tree)
    other = tmp_path / "autre"
    other.mkdir()
    write_binary_stl(other / "seul.stl", sphere)
    window.source_page.clear_roots()
    convert(qtbot, window, other)
    page = window.journal_page
    assert page.journal_combo.count() == 2 and page.table.rowCount() == 1  # le plus récent d'abord
    page.journal_combo.setCurrentIndex(1)
    assert page.table.rowCount() == first["total"]

    later = MainWindow()  # au lancement suivant, le dernier lot est proposé
    qtbot.addWidget(later)
    later.steps.setCurrentRow(4)
    assert later.journal_page.journal_combo.count() == 2 and later.journal_page.table.rowCount() == 1


def test_damaged_journal_is_reported(qtbot, window):
    folder = data_dir() / "journals"
    folder.mkdir(parents=True)
    (folder / "20260101-101500-000001-encode.sqlite").write_bytes(b"pas une base " * 100)
    window.steps.setCurrentRow(4)
    assert window.journal_page.summary_label.text() == tr("gui.journal.unreadable")
    assert not window.journal_page.retry_failed_button.isEnabled()


def test_retry_from_an_old_journal(qtbot, window, tmp_path, sphere, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    folder = tmp_path / "modeles"
    folder.mkdir()
    (folder / "a.stl").write_bytes(b"solid casse")
    window.convert_page.select_originals("replace")
    window.convert_page.replace_confirm.setChecked(True)
    assert convert(qtbot, window, folder)["failed"] == 1
    write_binary_stl(folder / "a.stl", sphere)
    sent = []
    monkeypatch.setattr("dracoconv.batch.send2trash", sent.append)
    monkeypatch.setattr("dracoconv.batch.recycle_bin_available", lambda path: True)

    later = MainWindow()
    qtbot.addWidget(later)
    later.steps.setCurrentRow(4)
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    later.journal_page.retry_failed_button.click()  # le lot remplaçait les originaux : confirmation, refusée
    assert not later.convert_page.running() and sent == []
    with qtbot.waitSignal(later.convert_page.finished, timeout=120_000) as done:
        later.journal_page.retry_failed_button.click()
    assert done.args[0]["failed"] == 0 and len(sent) == 1


def test_double_click_reveals_the_file(qtbot, window, model_tree, monkeypatch):
    convert(qtbot, window, model_tree)
    shown = []
    monkeypatch.setattr("dracoconv.gui.pages.journal.reveal", lambda path: shown.append(str(path)))
    table = window.journal_page.table
    table.cellDoubleClicked.emit(0, 0)
    table.cellDoubleClicked.emit(0, 1)
    assert shown == [table.item(0, 0).text(), table.item(0, 1).text()]
    os.remove(table.item(0, 1).text())
    table.cellDoubleClicked.emit(0, 1)  # produit disparu : montrer la source
    assert shown[-1] == table.item(0, 0).text()


def test_taskbar_turns_red_on_failure_and_yellow_when_paused(window, monkeypatch):
    from dracoconv.gui.taskbar import ERROR, NORMAL, PAUSED

    states = []
    monkeypatch.setattr(window._taskbar, "set_value", lambda hwnd, done, total, state=NORMAL: states.append(state))
    monkeypatch.setattr(window._taskbar, "set_state", lambda hwnd, state: states.append(state))
    page = window.convert_page
    page.failures = 0
    page.progressed.emit(1, 3)
    page.failures = 1
    page.progressed.emit(2, 3)
    page.progressed.emit(-1, 0)
    page.finished.emit({"failed": 1, "paused": None})
    page.finished.emit({"failed": 0, "paused": "disk_full"})
    assert states == [NORMAL, ERROR, ERROR, ERROR, PAUSED]
    window._clear_taskbar()
    page.finished.emit({"failed": 0, "paused": None})
    assert states[-2:] == [0, 0]
