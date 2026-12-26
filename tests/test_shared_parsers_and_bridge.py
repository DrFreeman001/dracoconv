"""Tests de la Phase 3 : parseurs partagés Bambu/Orca 3MF + OpenCASCADE STEP et pont PolyVault 3D."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import make_zip
from dracoconv.batch import BatchOptions, build_plan
from dracoconv.convert import encode_file
from dracoconv.io import LOSSY_KINDS, load_mesh
from dracoconv.io.sniff import FileKind, detect_kind
from dracoconv.polyvault_bridge import open_in_polyvault
from dracoconv.scan import scan
from dracoconv.settings import EncodeSettings


def _make_bambu_split_3mf(tmp_path: Path) -> Path:
    """Crée un .3mf multi-objets style Bambu Studio / OrcaSlicer (3D/Objects/object_1.model)."""
    obj_xml = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources>
    <object id="1" type="model">
      <mesh>
        <vertices>
          <vertex x="0" y="0" z="0"/><vertex x="20" y="0" z="0"/>
          <vertex x="20" y="20" z="0"/><vertex x="0" y="20" z="0"/>
          <vertex x="0" y="0" z="20"/><vertex x="20" y="0" z="20"/>
          <vertex x="20" y="20" z="20"/><vertex x="0" y="20" z="20"/>
        </vertices>
        <triangles>
          <triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="3" v3="2"/>
          <triangle v1="4" v2="5" v3="6"/><triangle v1="4" v2="6" v3="7"/>
          <triangle v1="0" v2="1" v3="5"/><triangle v1="0" v2="5" v3="4"/>
          <triangle v1="1" v2="2" v3="6"/><triangle v1="1" v2="6" v3="5"/>
          <triangle v1="2" v2="3" v3="7"/><triangle v1="2" v2="7" v3="6"/>
          <triangle v1="3" v2="0" v3="4"/><triangle v1="3" v2="4" v3="7"/>
        </triangles>
      </mesh>
    </object>
  </resources>
</model>""".encode("utf-8")

    root_xml = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter"
       xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
       xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">
  <resources>
    <object id="2" type="model">
      <components>
        <component p:path="/3D/Objects/object_1.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>
        <component p:path="/3D/Objects/object_1.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 100 0 0"/>
      </components>
    </object>
  </resources>
  <build>
    <item objectid="2"/>
  </build>
</model>""".encode("utf-8")

    return make_zip(
        tmp_path / "bambu_plate.3mf",
        {
            "3D/3dmodel.model": root_xml,
            "3D/Objects/object_1.model": obj_xml,
            "Metadata/model_settings.config": b"<config/>",
        },
    )


def test_bambu_split_component_3mf_loads_and_encodes(tmp_path: Path) -> None:
    src = _make_bambu_split_3mf(tmp_path)
    mesh = load_mesh(src)
    assert mesh.triangle_count() == 24
    assert mesh.max_extent() == pytest.approx(120.0)
    res = encode_file(src, tmp_path / "bambu_plate.drc", EncodeSettings(), skip_if_no_gain=False)
    assert res.state == "done" and res.dst is not None and res.dst.is_file()
    assert res.lossy_source is True


def test_opencascade_step_loads_encodes_and_never_replaces(tmp_path: Path) -> None:
    OCP_BRepPrim = pytest.importorskip("OCP.BRepPrimAPI")
    OCP_STEP = pytest.importorskip("OCP.STEPControl")

    shape = OCP_BRepPrim.BRepPrimAPI_MakeBox(40.0, 25.0, 15.0).Shape()
    step_path = tmp_path / "bracket.step"
    writer = OCP_STEP.STEPControl_Writer()
    writer.Transfer(shape, OCP_STEP.STEPControl_AsIs)
    writer.Write(str(step_path))

    assert detect_kind(step_path) is FileKind.STEP
    assert FileKind.STEP in LOSSY_KINDS

    mesh = load_mesh(step_path)
    assert mesh.triangle_count() >= 12
    assert mesh.max_extent() == pytest.approx(40.0, abs=0.2)

    res = encode_file(step_path, tmp_path / "bracket.drc", EncodeSettings(), skip_if_no_gain=False)
    assert res.state == "done" and res.dst is not None and res.dst.is_file()
    assert res.lossy_source is True

    # Safety check: STEP originals are NEVER replaceable even with confirm_replace=True
    inv = scan([step_path])
    plan = build_plan(inv, [step_path], EncodeSettings(), BatchOptions(originals="replace", confirm_replace=True))
    assert len(plan) == 1
    assert plan[0].replace_allowed is False


def test_step_iges_ratios_monotonic() -> None:
    root = Path(__file__).resolve().parent.parent
    r = json.loads((root / "dracoconv" / "data" / "ratios.json").read_text(encoding="utf-8"))
    for kind in ("step", "iges"):
        assert {"lossless", "q14", "q16", "q20", "q25"} <= set(r[kind])
        assert r[kind]["q14"] <= r[kind]["q16"] <= r[kind]["q20"] <= r[kind]["q25"] <= r[kind]["lossless"]


def test_polyvault_bridge_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    fake_pv = tmp_path / "polyvault.py"
    fake_pv.write_text("# stub\n", encoding="utf-8")
    monkeypatch.setenv("POLYVAULT3D_HOME", str(tmp_path))
    part = tmp_path / "gear.step"
    part.write_bytes(b"ISO-10303-21;")
    res = open_in_polyvault([part], dry_run=True)
    assert res["ok"] is True and res["mode"] == "cli"
    assert res["command"] == [sys.executable, str(fake_pv), "--open-path", str(part.resolve())]


def test_polyvault_bridge_exe_discovery_and_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    from dracoconv.polyvault_bridge import find_polyvault_entrypoint

    monkeypatch.delenv("POLYVAULT3D_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    part = tmp_path / "model.drc"
    part.write_bytes(b"DRACO")

    # Standard installed PolyVault3D.exe
    exe = tmp_path / "Programs" / "PolyVault3D" / "PolyVault3D.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    assert find_polyvault_entrypoint() == exe
    res = open_in_polyvault([part], dry_run=True)
    assert res["ok"] is True and res["mode"] == "cli"
    assert res["command"] == [str(exe), "--open-path", str(part.resolve())]
    assert res["command"][0] != sys.executable

    # No path opens Studio directly without --open-path
    res_no_path = open_in_polyvault([], dry_run=True)
    assert res_no_path["ok"] is True and res_no_path["command"] == [str(exe)]

    # Radiology fallback when standard PolyVault3D.exe is absent
    exe.unlink()
    rad_exe = tmp_path / "Programs" / "PolyVault3D-Radiology" / "PolyVault3D.exe"
    rad_exe.parent.mkdir(parents=True)
    rad_exe.write_bytes(b"MZ")
    assert find_polyvault_entrypoint() == rad_exe
    res_rad = open_in_polyvault([part], dry_run=True)
    assert res_rad["ok"] is True and res_rad["command"] == [str(rad_exe), "--open-path", str(part.resolve())]


def test_probe_polyvault_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dracoconv import polyvault_bridge as pv

    exe = tmp_path / "Programs" / "PolyVault3D" / "PolyVault3D.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.delenv("POLYVAULT3D_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(pv, "is_polyvault_running", lambda base_url="http://127.0.0.1:8765", *, timeout=0.5: True)

    status = pv.probe_polyvault_status()
    assert status == {"installed": True, "running": True, "entrypoint": str(exe)}

    monkeypatch.setattr(pv, "find_polyvault_entrypoint", lambda: None)
    monkeypatch.setattr(pv, "is_polyvault_running", lambda base_url="http://127.0.0.1:8765", *, timeout=0.5: False)
    status_missing = pv.probe_polyvault_status()
    assert status_missing == {"installed": False, "running": False, "entrypoint": None}


def test_gui_polyvault_companion_and_journal_action(qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from PySide6.QtWidgets import QTableWidgetItem
    from dracoconv.gui.main_window import MainWindow
    from dracoconv.i18n import set_language, tr

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    set_language("fr")

    calls: list[list[Path]] = []
    monkeypatch.setattr(
        "dracoconv.gui.main_window.probe_polyvault_status",
        lambda: {"installed": True, "running": True, "entrypoint": "C:/PolyVault3D.exe"},
    )
    monkeypatch.setattr(
        "dracoconv.gui.main_window.open_in_polyvault",
        lambda paths=None, *, dry_run=False: (calls.append(list(paths or [])), {"ok": True, "mode": "cli"})[1],
    )
    monkeypatch.setattr(
        "dracoconv.gui.pages.journal.open_in_polyvault",
        lambda paths=None, *, dry_run=False: (calls.append(list(paths or [])), {"ok": True, "mode": "cli"})[1],
    )

    w = MainWindow()
    qtbot.addWidget(w)

    # Sidebar companion card & live badge
    assert w.polyvault_card.parent() is w.sidebar_panel
    assert w.polyvault_open_button.text() == tr("gui.polyvault.open")
    w._apply_polyvault_status({"installed": True, "running": True, "entrypoint": "C:/PolyVault3D.exe"})
    assert w.polyvault_badge.property("state") == "running"
    assert w.polyvault_badge.text() == tr("gui.polyvault.status.running")

    w.set_language("en")
    assert w.polyvault_open_button.text() == "Open PolyVault 3D"
    assert w.journal_page.open_polyvault_button.text() == "Open in PolyVault 3D"
    assert w.polyvault_badge.text() == "Studio live"
    w.set_language("fr")

    w.polyvault_open_button.click()
    assert len(calls) == 1

    # Journal 1-click open: batch folder when no row selected, exact .drc when row selected
    out_dir = tmp_path / "converted"
    out_dir.mkdir()
    drc1 = out_dir / "part1.drc"
    drc2 = out_dir / "part2.drc"
    drc1.write_bytes(b"DRACO1")
    drc2.write_bytes(b"DRACO2")

    jp = w.journal_page
    jp.table.setRowCount(2)
    jp.table.setItem(0, 0, QTableWidgetItem(str(out_dir / "part1.stl")))
    jp.table.setItem(0, 1, QTableWidgetItem(str(drc1)))
    jp.table.setItem(1, 0, QTableWidgetItem(str(out_dir / "part2.stl")))
    jp.table.setItem(1, 1, QTableWidgetItem(str(drc2)))
    jp.open_polyvault_button.setEnabled(True)

    jp.table.clearSelection()
    assert jp.selected_polyvault_target() == out_dir
    jp.open_polyvault_button.click()
    assert calls[-1] == [out_dir]

    jp.table.selectRow(1)
    assert jp.selected_polyvault_target() == drc2
    jp.open_polyvault_button.click()
    assert calls[-1] == [drc2]
