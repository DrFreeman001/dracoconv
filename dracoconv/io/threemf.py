"""3MF : géométrie seule (y compris projets multi-objets Bambu Studio / OrcaSlicer).

Plateaux, réglages, couleurs et séparation des objets sont perdus lors de la conversion en .drc.
Lecture XML en streaming (ET.iterparse + extraction rapide <mesh>) pour éviter tout OOM sur gros plateaux.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np

from ..mesh import Mesh, MeshReadError
from ._trimesh import load_with_trimesh
from .paths import long_path

_VERTEX_RE = re.compile(rb'<vertex\s+x="([^"]*)"\s+y="([^"]*)"\s+z="([^"]*)"\s*/>')
_TRIANGLE_RE = re.compile(rb'<triangle\s+v1="(\d+)"\s+v2="(\d+)"\s+v3="(\d+)"[^/>]*/>')


def _norm_zip_member(raw: str) -> str:
    return raw.replace("\\", "/").lstrip("/").lower()


def _parse_3mf_matrix(raw: str | None) -> np.ndarray:
    mat = np.eye(4, dtype=np.float64)
    if not raw or not raw.strip():
        return mat
    vals = [float(x) for x in raw.strip().split()]
    if len(vals) != 12:
        return mat
    # 3MF 3x4 row-vector affine matrix: [m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32]
    mat[0, :3] = vals[0:3]
    mat[1, :3] = vals[3:6]
    mat[2, :3] = vals[6:9]
    mat[3, :3] = vals[9:12]
    return mat


def _apply_row_matrix(verts: np.ndarray, mat: np.ndarray) -> np.ndarray:
    if len(verts) == 0:
        return verts
    ones = np.ones((len(verts), 1), dtype=np.float64)
    hom = np.hstack([verts.astype(np.float64), ones])
    return (hom @ mat)[:, :3].astype(np.float32)


def _extract_fast_meshes(raw_xml: bytes) -> tuple[bytes, list[tuple[np.ndarray, np.ndarray]]]:
    """Remplace les blocs <mesh>…</mesh> simples par des repères avant iterparse (10× plus rapide, RAM bornée)."""
    fast: list[tuple[np.ndarray, np.ndarray]] = []
    pieces: list[bytes] = []
    start = 0
    while (begin := raw_xml.find(b"<mesh>", start)) >= 0:
        end = raw_xml.find(b"</mesh>", begin)
        if end < 0:
            break
        block = raw_xml[begin + 6:end]
        split = block.find(b"<triangles")
        if split >= 0:
            coords = _VERTEX_RE.findall(block, 0, split)
            corners = _TRIANGLE_RE.findall(block, split)
            if (coords and corners
                    and len(coords) == block.count(b"<vertex ", 0, split)
                    and len(corners) == block.count(b"<triangle ", split)):
                try:
                    v_arr = np.asarray(coords, dtype=np.float64).astype(np.float32).reshape(-1, 3)
                    f_arr = np.asarray(corners, dtype=np.uint32).reshape(-1, 3)
                    pieces.append(raw_xml[start:begin])
                    pieces.append(b'<mesh dcfast="%d"/>' % len(fast))
                    fast.append((v_arr, f_arr))
                    start = end + 7
                    continue
                except ValueError:
                    pass
        pieces.append(raw_xml[start:end + 7])
        start = end + 7
    if not fast:
        return raw_xml, fast
    pieces.append(raw_xml[start:])
    return b"".join(pieces), fast


def _parse_3mf_package_xml(data: bytes) -> Mesh | None:
    """Résout les archives 3MF multi-fichiers (Bambu Studio / OrcaSlicer <components p:path=...>) en streaming."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except (zipfile.BadZipFile, OSError):
        return None

    with zf:
        model_members = [n for n in zf.namelist() if n.lower().endswith(".model")]
        if not model_members:
            return None

        meshes_by_key: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}
        comps_by_key: dict[tuple[str, str], list[tuple[str, str, np.ndarray]]] = {}
        root_member = ""
        build_items: list[tuple[str, str, np.ndarray]] = []

        for member in model_members:
            norm_m = _norm_zip_member(member)
            if norm_m == "3d/3dmodel.model" or (not root_member and "/" not in norm_m.replace("3d/", "", 1)):
                root_member = norm_m
            try:
                info = zf.getinfo(member)
                # Pour les petits/moyens .model (< 32 Mio), pré-extraction regex ; sinon iterparse pur sur le flux ZIP.
                if info.file_size <= 32 * 1024 * 1024:
                    xml_bytes, fast_meshes = _extract_fast_meshes(zf.read(member))
                    stream = io.BytesIO(xml_bytes)
                else:
                    fast_meshes = []
                    stream = zf.open(member, "r")
            except Exception:
                continue

            try:
                cur_obj_id = ""
                in_build = False
                verts: list[tuple[float, float, float]] = []
                tris: list[tuple[int, int, int]] = []
                clist: list[tuple[str, str, np.ndarray]] = []
                with stream:
                    for event, elem in ET.iterparse(stream, events=("start", "end")):
                        tag = elem.tag.split("}")[-1].lower()
                        if event == "start":
                            if tag == "object":
                                cur_obj_id = elem.attrib.get("id", "")
                                verts, tris, clist = [], [], []
                            elif tag == "build" and norm_m == root_member:
                                in_build = True
                            continue
                        if tag == "mesh" and cur_obj_id and "dcfast" in elem.attrib:
                            idx = int(elem.attrib["dcfast"])
                            meshes_by_key[(norm_m, cur_obj_id)] = fast_meshes[idx]
                        elif tag == "vertex" and cur_obj_id:
                            verts.append((float(elem.attrib["x"]), float(elem.attrib["y"]), float(elem.attrib["z"])))
                            elem.clear()
                        elif tag == "triangle" and cur_obj_id:
                            tris.append((int(elem.attrib["v1"]), int(elem.attrib["v2"]), int(elem.attrib["v3"])))
                            elem.clear()
                        elif tag == "component" and cur_obj_id:
                            target_id = elem.attrib.get("objectid", "")
                            if target_id:
                                target_path = norm_m
                                for ak, av in elem.attrib.items():
                                    if ak == "path" or ak.endswith("}path"):
                                        target_path = _norm_zip_member(av)
                                        break
                                clist.append((target_path, target_id, _parse_3mf_matrix(elem.attrib.get("transform"))))
                            elem.clear()
                        elif tag == "object":
                            if cur_obj_id:
                                key = (norm_m, cur_obj_id)
                                if verts and tris and key not in meshes_by_key:
                                    meshes_by_key[key] = (
                                        np.asarray(verts, dtype=np.float32),
                                        np.asarray(tris, dtype=np.uint32),
                                    )
                                if clist:
                                    comps_by_key[key] = clist
                            cur_obj_id = ""
                            verts, tris, clist = [], [], []
                            elem.clear()
                        elif tag == "item" and in_build:
                            oid = elem.attrib.get("objectid", "")
                            if oid:
                                build_items.append((norm_m, oid, _parse_3mf_matrix(elem.attrib.get("transform"))))
                            elem.clear()
                        elif tag == "build":
                            in_build = False
                            elem.clear()
            except Exception:
                continue

        out_verts: list[np.ndarray] = []
        out_faces: list[np.ndarray] = []
        v_offset = 0

        def _emit(key: tuple[str, str], mat: np.ndarray, stack: set[tuple[str, str]]) -> None:
            nonlocal v_offset
            if key in stack:
                return
            if key in meshes_by_key:
                v_arr, f_arr = meshes_by_key[key]
                out_verts.append(_apply_row_matrix(v_arr, mat))
                out_faces.append(f_arr + np.uint32(v_offset))
                v_offset += len(v_arr)
            if key in comps_by_key:
                next_stack = stack | {key}
                for c_path, c_id, c_mat in comps_by_key[key]:
                    _emit((c_path, c_id), c_mat @ mat, next_stack)

        if build_items:
            for b_path, b_id, b_mat in build_items:
                _emit((b_path, b_id), b_mat, set())
        else:
            for key in meshes_by_key:
                _emit(key, np.eye(4, dtype=np.float64), set())

        if not out_verts or not out_faces:
            return None
        positions = np.vstack(out_verts).astype(np.float32, copy=False)
        faces = np.vstack(out_faces).astype(np.uint32, copy=False)
        mesh = Mesh(positions, faces, source_kind="3mf", source_size=len(data))
        mesh.validate()
        return mesh


def _has_split_3mf_objects(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            return any(n.lower().startswith("3d/objects/") and n.lower().endswith(".model") for n in zf.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


def threemf_from_bytes(data: bytes) -> Mesh:
    if _has_split_3mf_objects(data):
        parsed = _parse_3mf_package_xml(data)
        if parsed is not None:
            return parsed
    try:
        mesh = load_with_trimesh(data, "3mf", has_normals=False)
    except MeshReadError as exc:
        parsed = _parse_3mf_package_xml(data)
        if parsed is not None:
            return parsed
        if exc.reason in ("unreadable", "empty"):
            # Les projets 3MF sans géométrie exploitable sont ignorés plutôt qu'abîmés.
            raise MeshReadError("unsupported_3mf", str(exc)) from exc
        raise
    mesh.texcoords = mesh.colors = None
    mesh.source_kind, mesh.source_size = "3mf", len(data)
    return mesh


def read_3mf(path: Path) -> Mesh:
    with open(long_path(path), "rb") as f:
        mesh = threemf_from_bytes(f.read())
    mesh.source_path = Path(path)
    return mesh
