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
    fake_pv = tmp_path / "polyvault.py"
    fake_pv.write_text("# stub\n", encoding="utf-8")
    monkeypatch.setenv("POLYVAULT3D_HOME", str(tmp_path))
    part = tmp_path / "gear.step"
    part.write_bytes(b"ISO-10303-21;")
    res = open_in_polyvault([part], dry_run=True)
    assert res["ok"] is True and res["mode"] == "cli"
    assert "--open-path" in res["command"]
