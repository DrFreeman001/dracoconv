"""Bandeau permanent, pastilles des étapes et navigation libre."""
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



@pytest.fixture
def scanned(qtbot, window, model_tree):
    with qtbot.waitSignal(window.source_page.scanned, timeout=20_000):
        window.source_page.add_root(model_tree)
    return window


def enabled(window):
    from PySide6.QtCore import Qt

    return [bool(window.steps.item(i).flags() & Qt.ItemFlag.ItemIsEnabled) for i in range(5)]


def test_steps_open_once_there_are_files(qtbot, window, model_tree):
    assert enabled(window) == [True, True, False, False, True]
    assert window.step_status("source") == "action" and window.step_status("convert") == "locked"
    window.steps.setCurrentRow(1)
    window.next_button.click()  # saute les étapes fermées
    assert window.steps.currentRow() == 4
    with qtbot.waitSignal(window.source_page.scanned, timeout=20_000):
        window.source_page.add_root(model_tree)
        assert enabled(window) == [True] * 5 and window.step_status("source") == "running"
    assert [window.step_status(s) for s in ("source", "projection", "convert")] == ["done", "done", "action"]


def test_figures_follow_the_selection(qtbot, scanned):
    bar = scanned.summary_bar
    assert bar.files_value.text() == "5" and "→" in bar.size_value.text() and "%" in bar.saved_value.text()
    assert bar.convert_button.isEnabled()
    scanned.source_page.clear_roots()
    assert bar.files_value.text() == tr("gui.bar.nothing") and not bar.convert_button.isEnabled()


def test_bar_and_pages_share_direction_and_profile(window):
    bar, page = window.summary_bar, window.settings_page
    index = bar.profile_combo.findData("tolerance")
    bar.profile_combo.setCurrentIndex(index)
    bar.profile_combo.activated.emit(index)
    assert page.settings().tolerance_mm == 0.001
    page.save_profile_as("a moi")
    assert bar.profile_combo.currentText() == "a moi"
    page.rows["position_bits"].load(14)
    page.set_settings(page.settings())
    assert bar.profile_combo.currentData() == page.profile_combo.currentData() == "custom"
    bar.direction_combo.setCurrentIndex(1)
    bar.direction_combo.activated.emit(1)
    assert window.state.direction == "decode" and not bar.profile_combo.isEnabled()
    window.set_language("en")
    assert bar.direction_combo.currentText() == tr("gui.source.decode")


def test_convert_now(qtbot, scanned):
    with qtbot.waitSignal(scanned.convert_page.finished, timeout=120_000) as done:
        scanned.summary_bar.convert_button.click()
        assert scanned.steps.currentRow() == 3 and scanned.step_status("convert") == "running"
        assert not scanned.summary_bar.convert_button.isEnabled()
        assert not scanned.summary_bar.direction_combo.isEnabled()
    assert done.args[0]["done"] == 5
    assert scanned.step_status("journal") == "done" and scanned.summary_bar.direction_combo.isEnabled()


def test_convert_now_asks_before_replacing_originals(scanned, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    page, asked, started = scanned.convert_page, [], []
    page.select_originals("replace")
    monkeypatch.setattr(page, "_launch", lambda *_args: started.append(_args[0].close()))
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *args: asked.append(args[2]) or answers.pop(0))
    scanned.summary_bar.convert_button.click()
    assert asked == [tr("gui.convert.replace_confirm")] and not started and not page.replace_confirm.isChecked()
    scanned.summary_bar.convert_button.click()
    assert len(asked) == 2 and len(started) == 1


def test_window_fits_a_small_screen(window):
    assert window.minimumSizeHint().height() <= 700


@pytest.mark.parametrize("step", range(5))
def test_no_step_needs_scrolling_at_the_default_size(qtbot, scanned, step):
    scanned.show()
    scanned.steps.setCurrentRow(step)
    qtbot.wait(100)
    assert scanned.page_scroll.verticalScrollBar().maximum() == 0


def test_style_assets_exist():
    import re
    from pathlib import Path

    from dracoconv.gui.theme import _stylesheet

    for dark in (False, True):
        urls = re.findall(r'url\("([^"]+)"\)', _stylesheet(dark))
        assert len(urls) == 4 and all(Path(url).is_file() for url in urls)
