"""Tests de régression pour les optimisations Turbo NAS v0.5.0 de dracoconv."""
from __future__ import annotations

import os
import shutil
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import dracoconv.batch as batch_mod
import dracoconv.duplicates as dup_mod
import dracoconv.scan as scan_mod
import dracoconv.storage as storage_mod
from conftest import CUBE, make_zip, stl_bytes, write_binary_stl
from dracoconv.batch import BatchOptions, build_plan, check_free_space
from dracoconv.convert import write_atomic
from dracoconv.duplicates import DuplicateGroup, find_duplicates, fingerprint_bytes, fingerprint_stl_fast, to_discard
from dracoconv.io.sniff import FileKind
from dracoconv.io.threemf import threemf_from_bytes
from dracoconv.scan import DEFAULT_EXCLUDES, FileEntry, ScanOptions, scan
from dracoconv.settings import EncodeSettings


def test_nas_walk_excludes_traps_and_cloud_placeholders_and_zero_open_phase1(tmp_path, monkeypatch):
    """Phase 1 NAS n'ouvre aucun fichier, exclut @eaDir/#recycle et ignore les placeholders Cloud."""
    (tmp_path / "sub_a").mkdir()
    (tmp_path / "sub_b").mkdir()
    (tmp_path / "@eaDir").mkdir()
    (tmp_path / "#recycle").mkdir()
    write_binary_stl(tmp_path / "sub_a" / "ok.stl", CUBE)
    write_binary_stl(tmp_path / "@eaDir" / "trap.stl", CUBE)
    write_binary_stl(tmp_path / "#recycle" / "deleted.stl", CUBE)
    (tmp_path / "sub_b" / "good.obj").write_bytes(b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    (tmp_path / "sub_b" / "msvc.obj").write_bytes(b"\x4c\x01\x00\x00" + b"\x00" * 64)

    monkeypatch.setattr(scan_mod, "detect_storage_tier", lambda _p: "nas")

    phase1_done = False
    orig_walk_root = scan_mod._walk_root

    def wrapped_walk(*args, **kwargs):
        nonlocal phase1_done
        res = orig_walk_root(*args, **kwargs)
        phase1_done = True
        return res

    orig_detect = scan_mod.detect_kind

    def spy_detect(path: Path):
        assert phase1_done, "detect_kind ne doit pas être appelé pendant la marche Phase 1"
        return orig_detect(path)

    monkeypatch.setattr(scan_mod, "_walk_root", wrapped_walk)
    monkeypatch.setattr(scan_mod, "detect_kind", spy_detect)

    inv = scan([tmp_path], ScanOptions(archive_cache_path=tmp_path / "arch.sqlite"))
    assert "@eaDir" in DEFAULT_EXCLUDES and "#recycle" in DEFAULT_EXCLUDES
    names = sorted(e.path.name for e in inv.entries)
    assert names == ["good.obj", "ok.stl"]
    assert inv.ignored["compiler_obj"] == 1
    assert os.path.normcase(os.path.abspath(str(tmp_path / "sub_a"))) in inv.dir_files

    # Placeholder Cloud simulé : ignoré sans ouverture
    assert storage_mod.is_cloud_placeholder(SimpleNamespace(st_file_attributes=storage_mod.WIN_CLOUD_PLACEHOLDER_MASK))
    assert not storage_mod.is_cloud_placeholder(SimpleNamespace(st_file_attributes=0))


def test_archive_cache_zero_reopen_on_unchanged_zip(tmp_path, monkeypatch):
    """Un second scan d'un ZIP inchangé utilise ArchiveCache et ne rouvre pas l'archive."""
    make_zip(tmp_path / "kit.zip", {"part.stl": stl_bytes(CUBE), "readme.txt": b"hi"})
    cache_db = tmp_path / "archives_cache.sqlite"

    calls = 0
    orig_list = scan_mod.list_models_with_crc

    def spy_list(p: Path):
        nonlocal calls
        calls += 1
        return orig_list(p)

    monkeypatch.setattr(scan_mod, "list_models_with_crc", spy_list)

    opts = ScanOptions(archive_cache_path=cache_db)
    inv1 = scan([tmp_path], opts)
    inv2 = scan([tmp_path], opts)
    assert inv1.count(FileKind.ZIP) == 1 and inv2.count(FileKind.ZIP) == 1
    assert calls == 1


def test_build_plan_keep_mode_makes_zero_os_stat_and_safe_disk_usage_timeout(tmp_path, monkeypatch):
    """build_plan() en mode keep réutilise inv.dir_files sans aucun os.stat() ni lexists()."""
    stl = tmp_path / "piece.stl"
    write_binary_stl(stl, CUBE)
    drc = tmp_path / "piece.drc"
    drc.write_bytes(b"DRACO")
    st_mtime = stl.stat().st_mtime
    os.utime(drc, (st_mtime, st_mtime))

    inv = scan([tmp_path], ScanOptions(archive_cache_path=None))

    def forbid_stat(*_args, **_kwargs):
        raise AssertionError("os.stat ne doit pas être appelé par build_plan en mode keep")

    monkeypatch.setattr(os, "stat", forbid_stat)
    monkeypatch.setattr(os.path, "lexists", forbid_stat)

    plan = build_plan(inv, [tmp_path], EncodeSettings(), BatchOptions(direction="encode", originals="keep"))
    assert len(plan) == 1 and plan[0].skip_reason == "already_converted"

    # check_free_space ne doit pas geler si shutil.disk_usage bloque sur un partage SMB
    def slow_usage(_path):
        time.sleep(2.0)
        return shutil._ntuple_diskusage(100, 50, 50)

    monkeypatch.setattr(shutil, "disk_usage", slow_usage)
    t0 = time.perf_counter()
    assert check_free_space(tmp_path, 1 << 30) is True
    assert time.perf_counter() - t0 < 1.2


def test_write_atomic_streaming_and_threemf_iterparse(tmp_path):
    dst = tmp_path / "streamed.drc"
    payload = b"DRACO" + (b"\xAB" * (2 * 1024 * 1024 + 17))
    write_atomic(dst, payload, mtime=1700000000.0)
    assert dst.read_bytes() == payload

    # 3MF multi-objets lu via iterparse + pré-extraction rapide
    root_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'
        ' xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">'
        '<resources><object id="2" type="model"><components>'
        '<component p:path="/3D/Objects/part_1.model" objectid="1" />'
        '</components></object></resources>'
        '<build><item objectid="2" /></build></model>'
    )
    part_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        '<resources><object id="1" type="model"><mesh>'
        '<vertices><vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/></vertices>'
        '<triangles><triangle v1="0" v2="1" v3="2"/></triangles>'
        '</mesh></object></resources></model>'
    )
    tmf = tmp_path / "split.3mf"
    with zipfile.ZipFile(tmf, "w") as zf:
        zf.writestr("3D/3dmodel.model", root_xml)
        zf.writestr("3D/Objects/part_1.model", part_xml)
    mesh = threemf_from_bytes(tmf.read_bytes())
    assert len(mesh.faces) == 1 and len(mesh.positions) == 3


def test_duplicates_fast_stl_nas_pruning_and_include_zips(tmp_path, monkeypatch):
    """Fast-path STL binaire, élagage NAS 84 octets et détection inter-ZIP sans extraction."""
    raw = stl_bytes(CUBE)
    fp_regular = fingerprint_bytes(raw, FileKind.STL)
    fp_fast = fingerprint_stl_fast(raw)
    assert fp_fast is not None
    assert fp_fast.digest == fp_regular.digest
    assert fp_fast.triangles == fp_regular.triangles
    assert fp_fast.area == pytest.approx(fp_regular.area)
    assert fp_fast.volume == pytest.approx(fp_regular.volume)
    assert fp_fast.centroid == pytest.approx(fp_regular.centroid)
    assert fp_fast.spread == pytest.approx(fp_regular.spread)

    # Doublons inter-ZIP (disque <-> archive sans extraction)
    disk_copy = tmp_path / "disk_cube.stl"
    disk_copy.write_bytes(raw)
    make_zip(tmp_path / "archive.zip", {"inside/cube_copy.stl": raw})
    inv = scan([tmp_path], ScanOptions(archive_cache_path=None))

    rep_default = find_duplicates(inv.entries, cache_path=None, include_zips=False)
    assert rep_default.skipped_zips == 1 and len(rep_default.groups) == 0

    rep_zip = find_duplicates(inv.entries, cache_path=None, include_zips=True)
    assert rep_zip.skipped_zips == 0 and len(rep_zip.groups) == 1
    grp = rep_zip.groups[0]
    assert grp.identical is True
    assert any("::inside/cube_copy.stl" in str(e.path).replace("\\", "/") for e in grp.files)
    # Une entrée interne :: d'un ZIP n'est jamais sélectionnée pour la corbeille
    for rule in ("smallest", "newest", "shortest"):
        assert all("::" not in str(e.path) for e in to_discard(grp, rule))

    # Élagage NAS sur gros STL binaire unique (> seuil abaissé pour le test)
    monkeypatch.setattr(dup_mod, "detect_storage_tier", lambda _p: "nas")
    monkeypatch.setattr(dup_mod, "_NAS_PROBE_MIN_BYTES", 100)
    unique_stl = tmp_path / "unique_nas.stl"
    write_binary_stl(unique_stl, CUBE)
    # Un seul fichier de 12 triangles, aucun autre fichier dans la liste : ne doit jamais lire le corps entier
    calls = []
    orig_fp_file = dup_mod._fingerprint_file

    def spy_fp_file(p: str, k: str):
        calls.append(p)
        return orig_fp_file(p, k)

    monkeypatch.setattr(dup_mod, "_fingerprint_file", spy_fp_file)
    rep_pruned = find_duplicates(
        [FileEntry(unique_stl, FileKind.STL, unique_stl.stat().st_size, unique_stl.stat().st_mtime)],
        cache_path=None,
    )
    assert rep_pruned.examined == 1 and len(rep_pruned.groups) == 0
    assert calls == []
