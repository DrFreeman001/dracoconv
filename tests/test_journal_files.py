"""Journaux des lots : aucun fichier laissé ouvert, historique, relance (BUG-DC-06)."""
import os

import pytest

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
