"""Dossiers surveillés : passage unique, fichiers récents laissés pour plus tard, tâche planifiée, fenêtre."""
import os
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from conftest import write_binary_stl
from dracoconv import watch
from dracoconv.watch import WatchConfig, run_once, task_xml


@pytest.fixture(autouse=True)
def _normal_priority(monkeypatch):
    """Le passage baisse la priorité de son processus : pas celle de la suite de tests."""
    monkeypatch.setattr(watch, "_lower_priority", lambda: None)


def _age(path: Path, seconds: float) -> None:
    past = time.time() - seconds
    os.utime(path, (past, past))


def test_run_once_converts_settled_files_and_logs(tmp_path, sphere):
    folder = tmp_path / "téléchargements"
    folder.mkdir()
    write_binary_stl(folder / "ancien.stl", sphere)
    _age(folder / "ancien.stl", 3600)
    write_binary_stl(folder / "en-cours.stl", sphere)  # vient d'arriver : attend le passage suivant
    config = WatchConfig(folders=[str(folder), str(tmp_path / "absent")])

    summary = run_once(config)
    assert summary["done"] == 1 and summary["waiting"] == 1
    assert (folder / "ancien.drc").exists() and not (folder / "en-cours.drc").exists()
    assert (folder / "ancien.stl").exists()  # originaux gardés par défaut
    assert "1 converti(s)" in watch.read_log()[-1]

    _age(folder / "en-cours.stl", 3600)
    assert run_once(config)["done"] == 1
    assert run_once(config)["done"] == 0  # tout a déjà son .drc


def test_no_folder_is_logged(tmp_path):
    assert run_once(WatchConfig(folders=[str(tmp_path / "absent")]))["done"] == 0
    assert "aucun dossier" in watch.read_log()[-1]


def test_config_round_trip_and_fallbacks():
    WatchConfig(folders=["D:/Modèles"], profile="tolerance", originals="replace", interval_min=15).save()
    loaded = WatchConfig.load()
    assert loaded.folders == ["D:/Modèles"] and loaded.profile == "tolerance"
    assert loaded.originals == "replace" and loaded.interval_min == 15
    WatchConfig(interval_min=7, originals="mirror").save()
    loaded = WatchConfig.load()
    assert loaded.interval_min == 60 and loaded.originals == "keep"


def test_task_xml_is_valid_and_escaped():
    text = task_xml(360, (r"D:\3D Printing & Models\dracoconv-gui.exe", "--watch", r"D:\3D Printing & Models"),
                    user=r"PC\Moi")
    root = ET.fromstring(text.split("\n", 1)[1])
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    assert root.find(".//t:Exec/t:Command", ns).text == r"D:\3D Printing & Models\dracoconv-gui.exe"
    assert root.find(".//t:Repetition/t:Interval", ns).text == "PT360M"
    assert root.find(".//t:MultipleInstancesPolicy", ns).text == "IgnoreNew"
    assert root.find(".//t:LogonTrigger/t:UserId", ns).text == r"PC\Moi"


def test_launch_command_uses_windowless_python():
    program, arguments, _folder = watch.launch_command()
    assert arguments.endswith("--watch")
    assert Path(program).name.lower() in ("pythonw.exe", "python.exe", "dracoconv-gui.exe")


def test_dialog_saves_config_and_task(qtbot, tmp_path, monkeypatch):
    from dracoconv.gui.watch_dialog import WatchDialog

    calls = []
    monkeypatch.setattr(watch, "task_installed", lambda: False)
    monkeypatch.setattr(watch, "install_task", lambda config: calls.append(("install", config.interval_min)))
    monkeypatch.setattr(watch, "remove_task", lambda: calls.append(("remove",)))
    dialog = WatchDialog()
    qtbot.addWidget(dialog)
    dialog.folders.addItem(str(tmp_path))
    dialog.interval_combo.setCurrentIndex(dialog.interval_combo.findData(1440))
    dialog.replace_radio.setChecked(True)
    assert not dialog.save_button.isEnabled()  # la corbeille demande une confirmation
    dialog.replace_confirm.setChecked(True)
    dialog.enabled_box.setChecked(True)
    assert dialog.save()
    assert calls == [("install", 1440)]
    assert WatchConfig.load().originals == "replace" and WatchConfig.load().folders == [str(tmp_path)]
    dialog.enabled_box.setChecked(False)
    assert dialog.save() and calls[-1] == ("remove",)


def _dialog(qtbot, monkeypatch, calls, installed=True):
    from PySide6.QtWidgets import QMessageBox

    from dracoconv.gui.watch_dialog import WatchDialog

    monkeypatch.setattr(QMessageBox, "information", lambda *args: calls.append("message"))
    monkeypatch.setattr(watch, "task_installed", lambda: installed)
    monkeypatch.setattr(watch, "install_task", lambda config: calls.append(("install", config.profile)))
    monkeypatch.setattr(watch, "remove_task", lambda: calls.append("remove"))
    monkeypatch.setattr(watch, "run_task_now", lambda: calls.append(("run", WatchConfig.load().profile)))
    dialog = WatchDialog()
    qtbot.addWidget(dialog)
    return dialog


def test_run_now_saves_the_dialog_first_and_follows_the_log(qtbot, tmp_path, monkeypatch):
    WatchConfig(folders=[str(tmp_path)], profile="lossless").save()
    calls = []
    dialog = _dialog(qtbot, monkeypatch, calls)
    dialog.profile_combo.setCurrentIndex(dialog.profile_combo.findData("tolerance"))
    dialog.run_button.click()
    assert calls[:2] == [("install", "tolerance"), ("run", "tolerance")]
    watch._append_log("passage de test")
    qtbot.waitUntil(lambda: "passage de test" in dialog.log_view.toPlainText(), timeout=10_000)


def test_run_now_needs_a_complete_configuration(qtbot, tmp_path, monkeypatch):
    dialog = _dialog(qtbot, monkeypatch, [])
    assert not dialog.run_button.isEnabled()  # aucun dossier
    dialog.folders.addItem(str(tmp_path))
    assert dialog.run_button.isEnabled()
    dialog.replace_radio.setChecked(True)
    assert not dialog.run_button.isEnabled()  # corbeille non confirmée
    dialog.replace_confirm.setChecked(True)
    assert dialog.run_button.isEnabled()
    dialog.enabled_box.setChecked(False)
    assert not dialog.run_button.isEnabled()  # enregistrer retirerait la tâche à lancer


def test_run_now_stops_if_saving_fails(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    WatchConfig(folders=[str(tmp_path)]).save()
    calls = []
    dialog = _dialog(qtbot, monkeypatch, calls)

    def refuse(_config):
        raise OSError("refusé")

    monkeypatch.setattr(watch, "install_task", refuse)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: calls.append("alerte"))
    dialog.run_button.click()
    assert calls == ["alerte"]


def test_log_follows_the_language(tmp_path, sphere):
    from dracoconv.i18n import set_language

    write_binary_stl(tmp_path / "a.stl", sphere)
    _age(tmp_path / "a.stl", 3600)
    set_language("en")
    try:
        run_once(WatchConfig(folders=[str(tmp_path / "absent")]))
        run_once(WatchConfig(folders=[str(tmp_path)]))
    finally:
        set_language("fr")
    first, second = watch.read_log()[-2:]
    assert "no watched folder" in first and "1 converted" in second and "converti(s)" not in second
