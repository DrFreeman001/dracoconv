"""Commande équivalente fidèle à la fenêtre, profils renommés et supprimés (BUG-DC-09)."""
import shlex
from dataclasses import replace
from pathlib import Path

import pytest

from dracoconv.cli import build_parser, main
from dracoconv.config import load_prefs, save_prefs
from dracoconv.gui.main_window import MainWindow
from dracoconv.i18n import set_language, tr
from dracoconv.io.sniff import FileKind
from dracoconv.settings import EncodeSettings, delete_profile, rename_profile, save_profile, user_profiles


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


def parsed(window):
    """La commande affichée, relue par le vrai analyseur de la ligne de commande."""
    words = shlex.split(window.settings_page.command_line().replace("\\", "\\\\"))
    assert words[0] == "dracoconv"
    return build_parser().parse_args(words[1:])


def test_command_follows_direction_and_format(window, tmp_path):
    window.source_page.add_root(tmp_path)
    page = window.source_page
    page.direction_combo.setCurrentIndex(page.direction_combo.findData("decode"))
    window.convert_page.format_combo.setCurrentIndex(window.convert_page.format_combo.findData("ply"))
    args = parsed(window)
    assert args.command == "decode" and args.format == "ply" and args.paths == [tmp_path]
    assert window.settings_page.command_preview.text() == window.settings_page.command_line()


def test_command_carries_the_conversion_options(window, tmp_path):
    convert = window.convert_page
    window.source_page.add_root(tmp_path)
    window.settings_page.set_settings(replace(EncodeSettings(), position_bits=14))
    convert.workers_spin.setValue(1)
    convert.allow_no_gain.setChecked(True)
    convert.select_originals("mirror")
    convert.mirror_edit.setText(str(tmp_path / "mon miroir"))
    args = parsed(window)
    assert (args.command, args.originals, args.mirror_dir) == ("encode", "mirror", tmp_path / "mon miroir")
    assert args.workers == 1 and args.allow_no_gain and args.param_position_bits == 14
    assert window.settings_page.command_preview.text() == window.settings_page.command_line()


def test_command_confirms_replacing_only_when_the_user_did(window, tmp_path):
    window.source_page.add_root(tmp_path)
    window.convert_page.select_originals("replace")
    assert parsed(window).originals == "replace" and not parsed(window).replace_originals
    window.convert_page.replace_confirm.setChecked(True)
    assert parsed(window).replace_originals


def test_command_carries_the_filters(window, tmp_path):
    page = window.source_page
    page.add_root(tmp_path)
    assert parsed(window).kinds is None and not parsed(window).no_zip
    page.kind_boxes[FileKind.OBJ].setChecked(False)
    page.open_zips_box.setChecked(False)
    page.exclude_edit.setText("vieux modèles, brouillons")
    args = parsed(window)
    assert set(args.kinds.split(",")) == {"stl", "ply", "3mf", "zip"}
    assert args.no_zip and args.exclude == ["vieux modèles", "brouillons"]


def test_drive_root_is_quoted_safely(window):
    window.source_page.add_root(Path("D:\\"))
    assert '"D:\\\\"' in window.settings_page.command_line()  # une seule barre oblique avalerait le guillemet


def test_rename_profile_rules():
    save_profile("a", replace(EncodeSettings(), position_bits=12))
    save_profile("b", EncodeSettings())
    save_prefs({"watch": {"profile": "a"}})
    for wrong in ("", "  ", "lossless", "custom", "b"):
        with pytest.raises(ValueError):
            rename_profile("a", wrong)
    with pytest.raises(ValueError):
        rename_profile("absent", "c")
    rename_profile("a", " c ")
    assert list(user_profiles()) == ["c", "b"] and user_profiles()["c"].position_bits == 12
    assert load_prefs()["watch"]["profile"] == "c"  # les dossiers surveillés suivent


def test_rename_and_delete_from_the_window(window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    page = window.settings_page
    assert not page.rename_profile_button.isEnabled() and not page.delete_profile_button.isEnabled()
    page.set_settings(replace(EncodeSettings(), position_bits=18))
    page.save_profile_as("figurines")
    assert page.rename_profile_button.isEnabled() and page.delete_profile_button.isEnabled()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("statues", True))
    page.rename_profile_button.click()
    assert list(user_profiles()) == ["statues"] and page.profile_combo.currentData() == "statues"
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    page.delete_profile_button.click()
    assert list(user_profiles()) == ["statues"]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    page.delete_profile_button.click()
    assert user_profiles() == {} and page.profile_combo.findData("statues") < 0
    assert page.settings().position_bits == 18  # les réglages affichés ne bougent pas
    assert not page.delete_profile_button.isEnabled()


def test_profiles_command(capsys):
    save_profile("a", replace(EncodeSettings(), position_bits=12))
    assert main(["--lang", "fr", "profiles", "--rename", "a", "b"]) == 0
    capsys.readouterr()
    assert main(["--lang", "fr", "profiles"]) == 0
    out = capsys.readouterr().out
    assert "lossless" in out and "b" in out.split()
    assert main(["--lang", "fr", "profiles", "--delete", "lossless"]) == 2
    assert main(["--lang", "fr", "profiles", "--delete", "b"]) == 0 and user_profiles() == {}
    assert main(["--lang", "fr", "profiles", "--delete", "b"]) == 2
