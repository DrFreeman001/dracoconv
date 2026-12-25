"""3MF : géométrie seule (y compris projets multi-objets Bambu Studio / OrcaSlicer).

Plateaux, réglages, couleurs et séparation des objets sont perdus lors de la conversion en .drc.
"""
from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np

from ..mesh import Mesh, MeshReadError
from ._trimesh import load_with_trimesh
from .paths import long_path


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


def _parse_3mf_package_xml(data: bytes) -> Mesh | None:
    """Résout les archives 3MF multi-fichiers (Bambu Studio / OrcaSlicer <components p:path=...>)."""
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
                root = ET.fromstring(zf.read(member))
            except Exception:
                continue

            for elem in root.iter():
                tag = elem.tag.split("}")[-1].lower()
                if tag == "object":
                    obj_id = elem.attrib.get("id", "")
                    if not obj_id:
                        continue
                    key = (norm_m, obj_id)
                    for child in elem:
                        ctag = child.tag.split("}")[-1].lower()
                        if ctag == "mesh":
                            verts: list[tuple[float, float, float]] = []
                            tris: list[tuple[int, int, int]] = []
                            for mchild in child:
                                mtag = mchild.tag.split("}")[-1].lower()
                                if mtag == "vertices":
                                    for v in mchild:
                                        verts.append((float(v.attrib["x"]), float(v.attrib["y"]), float(v.attrib["z"])))
                                elif mtag == "triangles":
                                    for t in mchild:
                                        tris.append((int(t.attrib["v1"]), int(t.attrib["v2"]), int(t.attrib["v3"])))
                            if verts and tris:
                                meshes_by_key[key] = (
                                    np.asarray(verts, dtype=np.float32),
                                    np.asarray(tris, dtype=np.uint32),
                                )
                        elif ctag == "components":
                            clist: list[tuple[str, str, np.ndarray]] = []
                            for comp in child:
                                if comp.tag.split("}")[-1].lower() != "component":
                                    continue
                                target_id = comp.attrib.get("objectid", "")
                                if not target_id:
                                    continue
                                target_path = norm_m
                                for ak, av in comp.attrib.items():
                                    if ak == "path" or ak.endswith("}path"):
                                        target_path = _norm_zip_member(av)
                                        break
                                clist.append((target_path, target_id, _parse_3mf_matrix(comp.attrib.get("transform"))))
                            if clist:
                                comps_by_key[key] = clist
                elif tag == "build" and norm_m == root_member:
                    for item in elem:
                        if item.tag.split("}")[-1].lower() != "item":
                            continue
                        oid = item.attrib.get("objectid", "")
                        if oid:
                            build_items.append((norm_m, oid, _parse_3mf_matrix(item.attrib.get("transform"))))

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
