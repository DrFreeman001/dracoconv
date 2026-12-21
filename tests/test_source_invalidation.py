"""Une analyse ne vaut plus dès que les dossiers ou les filtres changent (BUG-DC-01)."""
from pathlib import Path

import pytest

from conftest import write_binary_stl
from dracoconv.gui.main_window import MainWindow
from dracoconv.i18n import set_language, tr
from dracoconv.io.sniff import FileKind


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


@pytest.fixture
def scanned(qtbot, window, model_tree):
    window.source_page.add_root(model_tree)
    with qtbot.waitSignal(window.source_page.scanned, timeout=20_000):
        window.source_page.start_scan()
    assert window.state.inventory.count() == 5
    return window


def test_adding_a_folder_scans_without_a_click(qtbot, window, model_tree):
    with qtbot.waitSignal(window.source_page.scanned, timeout=20_000):
        window.source_page.add_root(model_tree)
    assert window.state.inventory.count() == 5


def test_unchecking_a_kind_drops_the_plan_then_rescans(qtbot, scanned):
    page = scanned.source_page
    with qtbot.waitSignal(page.scanned, timeout=20_000):
        page.kind_boxes[FileKind.STL].setChecked(False)
        assert scanned.state.inventory is None
        assert not scanned.convert_page.start_button.isEnabled()
    assert scanned.state.inventory.count(FileKind.STL) == 0 and scanned.state.inventory.count() == 2


@pytest.mark.parametrize("change", [
    lambda page: page.open_zips_box.setChecked(False),
    lambda page: page.exclude_edit.setText("sub"),
])
def test_other_filters_invalidate_too(qtbot, scanned, change):
    with qtbot.waitSignal(scanned.source_page.scanned, timeout=20_000):
        change(scanned.source_page)
        assert scanned.state.inventory is None


def test_removing_the_only_folder_leaves_nothing_to_convert(qtbot, scanned):
    page = scanned.source_page
    page.roots_list.setCurrentRow(0)
    page.remove_button.click()
    assert scanned.state.inventory is None and scanned.state.roots == []
    assert not scanned.convert_page.start_button.isEnabled()
    qtbot.wait(700)
    assert scanned.state.inventory is None and page.table.rowCount() == 0


def test_change_during_a_scan_discards_its_result(qtbot, window, model_tree):
    page = window.source_page
    results = []
    page.scanned.connect(lambda inventory: results.append(inventory.count(FileKind.STL)))
    page.add_root(model_tree)
    page.start_scan()
    page.kind_boxes[FileKind.STL].setChecked(False)
    qtbot.waitUntil(lambda: bool(results), timeout=20_000)
    qtbot.wait(700)
    assert results == [0]


def test_scan_can_be_stopped(qtbot, window, model_tree):
    page = window.source_page
    page.add_root(model_tree)
    page.start_scan()
    page.stop_scan_button.click()
    qtbot.waitUntil(lambda: page._worker is None, timeout=20_000)
    assert window.state.inventory is None
    assert page.status_label.text() == tr("gui.source.stopped") and page.scan_button.isEnabled()
