"""Fichiers arrivant de l'Explorateur ou lâchés sur la fenêtre (BUG-DC-03)."""
from pathlib import Path

import pytest

from dracoconv.gui.main_window import MainWindow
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


def drop(window, path, modifiers=None):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, mime,
                       Qt.MouseButton.LeftButton, modifiers or Qt.KeyboardModifier.NoModifier)
    window.dropEvent(event)
    return event


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr("dracoconv.gui.main_window.monotonic", fake)
    return fake


def test_a_new_selection_replaces_the_previous_one(window, clock, tmp_path):
    window.open_paths([tmp_path / "a"], "encode")
    clock.now += 60
    window.open_paths([tmp_path / "b"], "encode")
    assert window.state.roots == [tmp_path / "b"] and window.source_page.roots_list.count() == 1


def test_files_of_one_explorer_selection_stay_together(window, clock, tmp_path):
    """L'Explorateur lance un processus par fichier : ils arrivent l'un après l'autre."""
    for name in "abc":
        window.open_paths([tmp_path / f"{name}.stl"], "encode")
        clock.now += 1
    assert [p.name for p in window.state.roots] == ["a.stl", "b.stl", "c.stl"]


def test_drop_replaces_and_ctrl_drop_adds(window, tmp_path):
    from PySide6.QtCore import Qt

    drop(window, tmp_path / "a")
    drop(window, tmp_path / "b")
    assert window.state.roots == [tmp_path / "b"]
    drop(window, tmp_path / "c", Qt.KeyboardModifier.ControlModifier)
    assert window.state.roots == [tmp_path / "b", tmp_path / "c"]


def test_drop_never_accepts_a_move(window, tmp_path):
    """Accepter un déplacement autoriserait l'Explorateur à effacer le fichier d'origine."""
    from PySide6.QtCore import Qt

    event = drop(window, tmp_path / "a", Qt.KeyboardModifier.ShiftModifier)
    assert event.isAccepted() and event.dropAction() == Qt.DropAction.CopyAction


def test_paths_wait_for_the_end_of_the_batch(qtbot, window, model_tree, tmp_path):
    with qtbot.waitSignal(window.source_page.scanned, timeout=20_000):
        window.source_page.add_root(model_tree)
    page = window.convert_page
    window.steps.setCurrentRow(3)
    other = tmp_path / "autre"
    other.mkdir()
    with qtbot.waitSignal(page.finished, timeout=120_000) as done:
        page.start_button.click()
        inventory = window.state.inventory
        window.open_paths([other], "decode")
        assert window.state.inventory is inventory and window.state.roots == [model_tree]
        assert window.state.direction == "encode" and window.steps.currentRow() == 3
        assert not window.source_page.isEnabled()
        assert window.statusBar().currentMessage() == tr("gui.batch.queued", n=1)
    assert done.args[0]["done"] == 5
    qtbot.waitUntil(lambda: window.state.roots == [other], timeout=5_000)
    assert window.source_page.isEnabled() and window.state.direction == "decode"
