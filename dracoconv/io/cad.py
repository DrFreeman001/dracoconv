"""Lecture CAO B-Rep (STEP, IGES) via OpenCASCADE (OCP) — parseur partagé avec PolyVault 3D."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from ..mesh import Mesh, MeshReadError
from .paths import long_path


def _tessellate_ocp_shape(shape: Any) -> tuple[np.ndarray, np.ndarray]:
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    bbox = Bnd_Box()
    BRepBndLib.Add_s(shape, bbox)
    if bbox.IsVoid():
        raise MeshReadError("empty")

    cmin = bbox.CornerMin()
    cmax = bbox.CornerMax()
    max_dim = max(cmax.X() - cmin.X(), cmax.Y() - cmin.Y(), cmax.Z() - cmin.Z(), 1.0)
    deflection = min(2.0, max(0.015, max_dim * 0.003))
    BRepMesh_IncrementalMesh(shape, deflection, False, 0.35, True)

    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    offset = 0
    fexp = TopExp_Explorer(shape, TopAbs_FACE)
    while fexp.More():
        face = TopoDS.Face(fexp.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is not None and tri.NbNodes() > 0 and tri.NbTriangles() > 0:
            trsf = loc.Transformation()
            nb_nodes = tri.NbNodes()
            for i in range(1, nb_nodes + 1):
                pt = tri.Node(i).Transformed(trsf)
                verts.append((pt.X(), pt.Y(), pt.Z()))
            is_rev = face.Orientation() == TopAbs_REVERSED
            nb_tris = tri.NbTriangles()
            for i in range(1, nb_tris + 1):
                n1, n2, n3 = tri.Triangle(i).Get()
                if is_rev:
                    faces.append((offset + n1 - 1, offset + n3 - 1, offset + n2 - 1))
                else:
                    faces.append((offset + n1 - 1, offset + n2 - 1, offset + n3 - 1))
            offset += nb_nodes
        fexp.Next()

    if not verts or not faces:
        raise MeshReadError("empty")
    return np.asarray(verts, dtype=np.float32), np.asarray(faces, dtype=np.uint32)


def cad_from_bytes(data: bytes, kind: str) -> Mesh:
    """Tesselle un fichier STEP ou IGES en maillage triangulé (géométrie seule)."""
    if not data:
        raise MeshReadError("empty")
    try:
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.IGESControl import IGESControl_Reader
        from OCP.STEPControl import STEPControl_Reader
    except ImportError as exc:
        raise MeshReadError("cad_engine_unavailable", str(exc)) from exc

    suffix = ".step" if kind == "step" else ".iges"
    fd, tmp_name = tempfile.mkstemp(prefix="dracoconv_cad_", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        reader: Any = STEPControl_Reader() if kind == "step" else IGESControl_Reader()
        if reader.ReadFile(tmp_name) != IFSelect_RetDone:
            raise MeshReadError("unreadable")
        reader.TransferRoots()
        shape = reader.OneShape()
        if shape is None or shape.IsNull():
            raise MeshReadError("empty")
        positions, faces = _tessellate_ocp_shape(shape)
    except MeshReadError:
        raise
    except Exception as exc:
        raise MeshReadError("unreadable", str(exc)) from exc
    finally:
        try:
            os.remove(tmp_name)
        except OSError:
            pass

    mesh = Mesh(positions, faces, source_kind=kind, source_size=len(data))
    mesh.validate()
    return mesh


def step_from_bytes(data: bytes) -> Mesh:
    return cad_from_bytes(data, "step")


def iges_from_bytes(data: bytes) -> Mesh:
    return cad_from_bytes(data, "iges")


def read_step(path: Path) -> Mesh:
    with open(long_path(path), "rb") as f:
        mesh = step_from_bytes(f.read())
    mesh.source_path = Path(path)
    return mesh


def read_iges(path: Path) -> Mesh:
    with open(long_path(path), "rb") as f:
        mesh = iges_from_bytes(f.read())
    mesh.source_path = Path(path)
    return mesh
