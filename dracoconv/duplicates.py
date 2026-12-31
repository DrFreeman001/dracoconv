"""Recherche des doublons de modèles 3D. Lecture seule (Turbo NAS, STL zéro-copie, WAL 150k, CRC-32 ZIP).

Deux sortes de doublons :
- fichiers identiques octet pour octet ;
- même modèle sous une autre forme : un STL et le .drc qui en vient, ou deux .drc du même modèle faits avec
  d'autres réglages ou une ancienne version de dracoconv.

Le second cas ne peut pas se juger sur le contenu exact : Draco arrondit les coordonnées. Chaque modèle est
donc résumé par des mesures qui ne dépendent ni de l'ordre des triangles ni de la position du modèle (nombre
de triangles, dimensions, surface, volume, centre et répartition de la surface), comparées avec une tolérance
qui couvre l'arrondi de Draco. Un déplacement de trou ou une variante paramétrique change le centre ou la
répartition, et ne passe pas pour un doublon.

Les mesures sont gardées dans un cache SQLite WAL (%LOCALAPPDATA%\\dracoconv\\empreintes.sqlite) : une seconde
recherche ne relit que les fichiers nouveaux ou modifiés.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import struct
import threading
import zipfile
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .config import data_dir
from .io.archive import ArchiveCache, default_archive_cache, list_models_with_crc, stream_zip_members_blake2b
from .io.paths import long_path
from .io.sniff import MODEL_KINDS, FileKind
from .io.stl import _FACET
from .mesh import MeshReadError
from .scan import FileEntry
from .storage import detect_storage_tier

#: Version des mesures : la changer invalide le cache.
FINGERPRINT_VERSION = 1
#: Tolérances relatives (à la plus grande dimension, ou à la valeur mesurée).
SIZE_TOLERANCE = 2e-3
MEASURE_TOLERANCE = 5e-3
KINDS = frozenset(MODEL_KINDS | {FileKind.DRC})
#: Au-delà de ce seuil de triangles, le fast-path STL binaire zéro-copie évite merge_vertices (np.unique).
_FAST_STL_MIN_TRIS = 50_000
#: Seuil de taille au-delà duquel un STL binaire sur NAS est sondé sur 84 octets avant téléchargement complet.
_NAS_PROBE_MIN_BYTES = 1 << 20
_CACHE_BATCH_SIZE = 250
_CACHE_QUERY_CHUNK = 500


def is_archive_member_path(path: Path | str) -> bool:
    return "::" in str(path)


@dataclass(frozen=True)
class Fingerprint:
    digest: str  # empreinte du contenu exact
    vertices: int
    triangles: int
    size: tuple[float, float, float]  # dimensions de la boîte englobante
    area: float
    volume: float
    centroid: tuple[float, float, float]  # centre de la surface, depuis le coin de la boîte
    spread: tuple[float, float, float]  # écart type de la surface autour de ce centre, par axe

    def extent(self) -> float:
        return max(self.size) if self.size else 0.0


@dataclass
class DuplicateGroup:
    files: list[FileEntry]
    identical: bool  # tous identiques octet pour octet

    @property
    def total(self) -> int:
        return sum(e.size for e in self.files)

    @property
    def recoverable(self) -> int:
        """Place libérée en ne gardant que le plus petit fichier du groupe."""
        return self.total - min(e.size for e in self.files)


@dataclass
class DuplicateReport:
    groups: list[DuplicateGroup] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    examined: int = 0
    skipped_zips: int = 0

    @property
    def recoverable(self) -> int:
        return sum(g.recoverable for g in self.groups)


#: Sélections toutes faites de la fenêtre « Doublons ».
RULES = ("converted", "smallest", "newest", "shortest")


def to_discard(group: DuplicateGroup, rule: str) -> list[FileEntry]:
    """Fichiers du groupe à écarter selon ``rule`` ; il en reste toujours au moins un.

    « converted » : les originaux dont un .drc est dans le groupe. « smallest », « newest », « shortest » :
    tout sauf le plus petit, le plus récent, ou celui au chemin le plus court. Un 3MF n'est écarté que face à
    des copies exactes : sinon il porte aussi des plateaux, couleurs et réglages que les autres n'ont pas.
    Une entrée interne d'archive ZIP (``::``) n'est jamais sélectionnée pour la corbeille.
    """
    if rule == "converted":
        converted = any(e.kind == FileKind.DRC for e in group.files)
        chosen = [e for e in group.files if converted and e.kind != FileKind.DRC]
    else:
        def path_key(e: FileEntry) -> tuple:
            return len(str(e.path)), str(e.path)

        order = {"smallest": lambda e: (e.size, *path_key(e)), "newest": lambda e: (-e.mtime, *path_key(e)),
                 "shortest": path_key}[rule]
        kept = min(group.files, key=order)
        chosen = [e for e in group.files if e is not kept]
    return [
        e for e in chosen
        if not is_archive_member_path(e.path) and (group.identical or e.kind != FileKind.THREEMF)
    ]


def write_csv(report: DuplicateReport, path: Path) -> None:
    """Un fichier par ligne : groupe, sorte de doublon, chemin, format, taille."""
    import csv

    with open(long_path(path), "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["group", "identical", "path", "kind", "size", "group_recoverable"])
        for number, group in enumerate(report.groups, 1):
            for entry in group.files:
                writer.writerow([number, int(group.identical), str(entry.path), entry.kind.value, entry.size,
                                 group.recoverable])


def _read_mesh(kind: FileKind, data: bytes):
    if kind is FileKind.DRC:
        from .engine import decoder

        return decoder().decode(data)
    from .io import mesh_from_bytes

    return mesh_from_bytes(kind, data)


def _fingerprint_from_tris(digest: str, tris: np.ndarray, vertices_count: int) -> Fingerprint:
    """Calcule les mesures géométriques d'une soupe de triangles (K×3×3, float64) sans fusion de sommets."""
    if len(tris) == 0:
        raise MeshReadError("empty")
    if not np.isfinite(tris).all():
        raise MeshReadError("unreadable")
    flat = tris.reshape(-1, 3)
    low, high = flat.min(axis=0), flat.max(axis=0)
    size = high - low
    cross = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    keep = areas > 0
    tris, areas, cross = tris[keep], areas[keep], cross[keep]
    area = float(areas.sum())
    if area > 0:
        centers = tris.mean(axis=1) - low
        centroid = (centers * areas[:, None]).sum(axis=0) / area
        spread = np.sqrt((((centers - centroid) ** 2) * areas[:, None]).sum(axis=0) / area)
        volume = abs(float(np.einsum("ij,ij->", tris[:, 0], cross))) / 6.0
    else:
        centroid = (flat - low).mean(axis=0)
        spread = (flat - low).std(axis=0)
        volume = 0.0
    return Fingerprint(digest, int(vertices_count), int(len(tris)), tuple(map(float, size)), area, volume,
                       tuple(map(float, centroid)), tuple(map(float, spread)))


def fingerprint_stl_fast(data: bytes) -> Fingerprint | None:
    """Chemin rapide zéro-copie pour STL binaire : évite merge_vertices (np.unique) sur les gros maillages."""
    size = len(data)
    if size < 84:
        return None
    declared = int(struct.unpack_from("<I", data, 80)[0])
    if declared <= 0 or size != 84 + 50 * declared:
        return None
    digest = hashlib.blake2b(data, digest_size=16).hexdigest()
    tris = np.frombuffer(data, dtype=_FACET, count=declared, offset=84)["vertices"].astype(np.float64)
    return _fingerprint_from_tris(digest, tris, vertices_count=declared * 3)


def fingerprint_bytes(data: bytes, kind: FileKind) -> Fingerprint:
    """Mesures d'un modèle (contenu d'un fichier STL, OBJ, PLY, 3MF ou DRC)."""
    if kind is FileKind.STL and len(data) >= 84:
        declared = int(struct.unpack_from("<I", data, 80)[0])
        if declared > _FAST_STL_MIN_TRIS and len(data) == 84 + 50 * declared:
            fast = fingerprint_stl_fast(data)
            if fast is not None:
                return fast
    digest = hashlib.blake2b(data, digest_size=16).hexdigest()
    mesh = _read_mesh(kind, data)
    mesh.validate()
    points = mesh.positions.astype(np.float64)
    low, high = points.min(axis=0), points.max(axis=0)
    size = high - low
    tris = points[mesh.faces] if len(mesh.faces) else np.zeros((0, 3, 3))
    cross = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]) if len(tris) else np.zeros((0, 3))
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    keep = areas > 0
    tris, areas, cross = tris[keep], areas[keep], cross[keep]
    area = float(areas.sum())
    if area > 0:
        centers = tris.mean(axis=1) - low
        centroid = (centers * areas[:, None]).sum(axis=0) / area
        spread = np.sqrt((((centers - centroid) ** 2) * areas[:, None]).sum(axis=0) / area)
        volume = abs(float(np.einsum("ij,ij->", tris[:, 0], cross))) / 6.0
    else:  # nuage de points : la répartition des points remplace celle de la surface
        centroid = (points - low).mean(axis=0)
        spread = (points - low).std(axis=0)
        volume = 0.0
    return Fingerprint(digest, int(len(points)), int(len(tris)), tuple(map(float, size)), area, volume,
                       tuple(map(float, centroid)), tuple(map(float, spread)))


def _fingerprint_file(path_text: str, kind_value: str) -> tuple[str, dict | None, str | None]:
    """Travail d'un processus : (chemin, mesures ou None, raison de l'échec)."""
    from .convert import reason_for

    try:
        with open(long_path(Path(path_text)), "rb") as f:
            data = f.read()
        return path_text, asdict(fingerprint_bytes(data, FileKind(kind_value))), None
    except Exception as exc:  # noqa: BLE001 - un fichier illisible ne doit pas arrêter la recherche
        return path_text, None, reason_for(exc)


def _probe_binary_stl_triangles(path: Path, size: int) -> int | None:
    """Lit uniquement les 84 premiers octets d'un STL sur NAS pour connaître son nombre exact de triangles."""
    if size < 84 or (size - 84) % 50 != 0:
        return None
    try:
        with open(long_path(path), "rb") as f:
            head = f.read(84)
        if len(head) < 84:
            return None
        declared = int(struct.unpack_from("<I", head, 80)[0])
        if declared > 0 and size == 84 + 50 * declared:
            return declared
    except OSError:
        pass
    return None


def _close(a: float, b: float, tolerance: float, floor: float) -> bool:
    return abs(a - b) <= tolerance * max(abs(a), abs(b)) + floor


def same_model(a: Fingerprint, b: Fingerprint) -> bool:
    """Vrai si les deux mesures décrivent le même modèle, à l'arrondi de Draco près."""
    if a.digest == b.digest:
        return True
    if a.triangles != b.triangles or (a.triangles == 0 and a.vertices != b.vertices):
        return False
    extent = max(a.extent(), b.extent())
    if extent <= 0:
        return False
    step = SIZE_TOLERANCE * extent
    for x, y in zip(a.size + a.centroid + a.spread, b.size + b.centroid + b.spread):
        if abs(x - y) > step:
            return False
    return (_close(a.area, b.area, MEASURE_TOLERANCE, step * step)
            and _close(a.volume, b.volume, MEASURE_TOLERANCE, step * extent * extent * 1e-3))


class _Cache:
    """Mesures déjà faites, par chemin, taille et date de modification (SQLite WAL batché 150k)."""

    def __init__(self, path: Path | None):
        self._db = None
        self._pending: list[tuple[str, int, float, int, str]] = []
        if path is None:
            return
        try:
            os.makedirs(long_path(Path(path).parent), exist_ok=True)
            self._db = sqlite3.connect(str(path), check_same_thread=False)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.execute("PRAGMA temp_store=MEMORY")
            self._db.execute("CREATE TABLE IF NOT EXISTS prints (path TEXT PRIMARY KEY, size INTEGER, "
                             "mtime REAL, version INTEGER, data TEXT)")
            self._db.commit()
        except sqlite3.Error:
            self._db = None

    def get(self, entry: FileEntry) -> Fingerprint | None:
        if self._db is None:
            return None
        row = self._db.execute("SELECT size, mtime, version, data FROM prints WHERE path = ?",
                               (str(entry.path).lower(),)).fetchone()
        if row is None or row[0] != entry.size or row[1] != entry.mtime or row[2] != FINGERPRINT_VERSION:
            return None
        return _from_dict(json.loads(row[3]))

    def get_many(self, entries: list[FileEntry]) -> dict[int, Fingerprint]:
        """Charge en bloc les empreintes connues (requêtes groupées de 500 chemins)."""
        found: dict[int, Fingerprint] = {}
        if self._db is None or not entries:
            return found
        by_key: dict[str, list[int]] = {}
        for idx, entry in enumerate(entries):
            by_key.setdefault(str(entry.path).lower(), []).append(idx)
        keys = list(by_key)
        for start in range(0, len(keys), _CACHE_QUERY_CHUNK):
            chunk = keys[start:start + _CACHE_QUERY_CHUNK]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._db.execute(
                f"SELECT path, size, mtime, version, data FROM prints WHERE path IN ({placeholders})",
                chunk,
            ).fetchall()
            for path_key, size, mtime, version, raw in rows:
                if version != FINGERPRINT_VERSION:
                    continue
                for idx in by_key.get(path_key, ()):
                    entry = entries[idx]
                    if entry.size == size and entry.mtime == mtime:
                        found[idx] = _from_dict(json.loads(raw))
        return found

    def put(self, entry: FileEntry, value: Fingerprint) -> None:
        if self._db is None:
            return
        self._pending.append(
            (str(entry.path).lower(), entry.size, entry.mtime, FINGERPRINT_VERSION, json.dumps(asdict(value)))
        )
        if len(self._pending) >= _CACHE_BATCH_SIZE:
            self.flush()

    def flush(self) -> None:
        if self._db is None or not self._pending:
            return
        self._db.executemany("INSERT OR REPLACE INTO prints VALUES (?, ?, ?, ?, ?)", self._pending)
        self._db.commit()
        self._pending.clear()

    def close(self) -> None:
        if self._db is not None:
            self.flush()
            self._db.close()
            self._db = None


def _from_dict(data: dict) -> Fingerprint:
    return Fingerprint(**{k: tuple(v) if isinstance(v, list) else v for k, v in data.items()})


def default_cache() -> Path:
    return data_dir() / "empreintes.sqlite"


def group(prints: dict[int, Fingerprint]) -> list[list[int]]:
    """Regroupe les numéros dont les mesures décrivent le même modèle (union de proches en proches)."""
    parent = {i: i for i in prints}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_digest: dict[str, int] = {}
    buckets: dict[tuple, list[int]] = {}
    for i, fp in prints.items():
        if fp.digest in by_digest:
            parent[root(i)] = root(by_digest[fp.digest])
        else:
            by_digest[fp.digest] = i
        buckets.setdefault((fp.triangles, fp.vertices if fp.triangles == 0 else -1), []).append(i)
    for members in buckets.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda i: prints[i].area)
        for n, i in enumerate(members):
            a = prints[i]
            limit = a.area * (1 + 2 * MEASURE_TOLERANCE) + (SIZE_TOLERANCE * a.extent()) ** 2 * 2
            for j in members[n + 1:]:
                b = prints[j]
                if b.area > limit:
                    break
                if root(i) != root(j) and same_model(a, b):
                    parent[root(j)] = root(i)
    groups: dict[int, list[int]] = {}
    for i in prints:
        groups.setdefault(root(i), []).append(i)
    return [sorted(g) for g in groups.values() if len(g) > 1]


def _distinct(files: list[FileEntry]) -> list[FileEntry]:
    """Un seul chemin par fichier réel : jonction, lecteur réseau ou lien physique mènent au même contenu.

    Sans cela, le fichier passerait pour son propre doublon et « garder le plus petit » écarterait le seul exemplaire.
    """
    kept: dict[object, FileEntry] = {}
    for entry in files:
        if is_archive_member_path(entry.path):
            kept.setdefault(str(entry.path).lower(), entry)
            continue
        try:
            stat = os.stat(long_path(entry.path))
            key: object = (stat.st_dev, stat.st_ino) if stat.st_ino else entry.path
        except OSError:
            key = entry.path
        kept.setdefault(key, entry)
    return list(kept.values())


def _process_todo(
    todo: list[int],
    models: list[FileEntry],
    workers: int,
    record: Callable[[int, dict | None, str | None], None],
    stop: threading.Event | None,
) -> None:
    if not todo:
        return
    if workers <= 1 or len(todo) < 4:
        for index in todo:
            if stop is not None and stop.is_set():
                break
            record(index, *_fingerprint_file(str(models[index].path), models[index].kind.value)[1:])
        return
    from .batch import _single_threaded_children

    queue = list(reversed(todo))
    while queue and not (stop is not None and stop.is_set()):
        running: dict = {}
        try:
            with _single_threaded_children(), ProcessPoolExecutor(max_workers=workers) as pool:
                while queue or running:
                    while queue and len(running) < workers * 2 and not (stop is not None and stop.is_set()):
                        index = queue.pop()
                        running[pool.submit(_fingerprint_file, str(models[index].path),
                                            models[index].kind.value)] = index
                    if not running:
                        break
                    finished, _ = wait(running, timeout=0.5, return_when=FIRST_COMPLETED)
                    for future in finished:
                        result = future.result()  # BrokenProcessPool si un processus est mort
                        record(running.pop(future), *result[1:])
        except BrokenProcessPool:
            for index in running.values():
                record(index, None, "out_of_memory")


def _find_zip_exact_matches(
    zip_entries: list[FileEntry],
    models: list[FileEntry],
    prints: dict[int, Fingerprint],
    stop: threading.Event | None,
) -> dict[str, list[FileEntry]]:
    """Détecte les copies exactes dans les archives ZIP via (taille, CRC-32) + BLAKE2b en streaming."""
    if not zip_entries:
        return {}
    disk_sizes = {models[i].size for i in prints}
    cache = ArchiveCache(default_archive_cache())
    all_members: list[tuple[FileEntry, str, FileKind, int, int]] = []
    crc_counts: Counter[tuple[int, int]] = Counter()
    try:
        for z_entry in zip_entries:
            if stop is not None and stop.is_set():
                break
            listed = cache.get(z_entry.path, z_entry.size, z_entry.mtime)
            if listed is None:
                try:
                    listed = list_models_with_crc(z_entry.path)
                except (zipfile.BadZipFile, OSError, NotImplementedError):
                    continue
                cache.put(z_entry.path, z_entry.size, z_entry.mtime, listed)
            for member_name, kind, fsize, _csize, crc in listed:
                if fsize <= 0:
                    continue
                all_members.append((z_entry, member_name, kind, fsize, crc))
                crc_counts[(fsize, crc)] += 1
    finally:
        cache.close()

    # Ne streamer que les entrées ZIP susceptibles d'être un doublon (taille présente sur disque ou (taille, CRC) >= 2).
    by_zip: dict[Path, list[tuple[FileEntry, str, FileKind, int]]] = {}
    for z_entry, member_name, kind, fsize, crc in all_members:
        if fsize in disk_sizes or crc_counts[(fsize, crc)] >= 2:
            by_zip.setdefault(z_entry.path, []).append((z_entry, member_name, kind, fsize))

    by_digest: dict[str, list[FileEntry]] = {}
    for z_path, candidates in by_zip.items():
        if stop is not None and stop.is_set():
            break
        digests = stream_zip_members_blake2b(z_path, [m for _, m, _, _ in candidates], digest_size=16, stop=stop)
        for z_entry, member_name, kind, fsize in candidates:
            digest = digests.get(member_name)
            if digest:
                virtual_entry = FileEntry(Path(f"{z_path}::{member_name}"), kind, fsize, z_entry.mtime)
                by_digest.setdefault(digest, []).append(virtual_entry)
    return by_digest


def find_duplicates(
    entries: list[FileEntry],
    workers: int = 1,
    on_progress: Callable[[int, int], None] | None = None,
    stop: threading.Event | None = None,
    cache_path: Path | None | bool = True,
    include_zips: bool = False,
) -> DuplicateReport:
    """Cherche les doublons parmi les fichiers recensés (et optionnellement dans les ZIP via CRC-32)."""
    report = DuplicateReport()
    models = [e for e in entries if e.kind in KINDS]
    zip_entries = [e for e in entries if e.kind is FileKind.ZIP]
    report.skipped_zips = 0 if include_zips else len(zip_entries)
    cache = _Cache(default_cache() if cache_path is True else (cache_path or None))
    prints = cache.get_many(models)
    todo = [index for index in range(len(models)) if index not in prints]
    done = len(prints)
    if on_progress is not None:
        on_progress(done, len(models))

    def record(index: int, data: dict | None, reason: str | None) -> None:
        nonlocal done
        done += 1
        if data is None:
            report.failed.append((models[index].path, reason or "unreadable"))
        else:
            prints[index] = _from_dict(data)
            cache.put(models[index], prints[index])
        if on_progress is not None:
            on_progress(done, len(models))

    try:
        # Sur NAS, sonder sur 84 octets les gros STL binaires (> 1 Mio) pour élaguer les uniques sans téléchargement.
        nas_big_stl = [
            i for i in todo
            if models[i].kind is FileKind.STL
            and models[i].size >= _NAS_PROBE_MIN_BYTES
            and detect_storage_tier(models[i].path) == "nas"
        ]
        nas_set = set(nas_big_stl)
        regular_todo = [i for i in todo if i not in nas_set]

        _process_todo(regular_todo, models, workers, record, stop)

        if nas_big_stl and not (stop is not None and stop.is_set()):
            size_counts = Counter(m.size for m in models)
            probed: dict[int, int | None] = {}
            with ThreadPoolExecutor(max_workers=min(6, len(nas_big_stl))) as pool:
                futures = {pool.submit(_probe_binary_stl_triangles, models[i].path, models[i].size): i for i in nas_big_stl}
                for future, idx in futures.items():
                    probed[idx] = future.result()

            known_tris = [fp.triangles for fp in prints.values() if fp.triangles > 0]
            probed_counts = Counter(t for t in probed.values() if t is not None)
            needed_nas: list[int] = []
            pruned_nas = 0
            for idx in nas_big_stl:
                tris = probed[idx]
                if tris is None or size_counts[models[idx].size] > 1 or probed_counts[tris] > 1:
                    needed_nas.append(idx)
                    continue
                low_tri = max(1, int(tris * 0.995))
                if any(low_tri <= kt <= tris for kt in known_tris):
                    needed_nas.append(idx)
                else:
                    pruned_nas += 1
                    done += 1
                    if on_progress is not None:
                        on_progress(done, len(models))
            _process_todo(needed_nas, models, workers, record, stop)
            report.examined = len(prints) + pruned_nas
        else:
            report.examined = len(prints)
    finally:
        cache.close()

    zip_by_digest = _find_zip_exact_matches(zip_entries, models, prints, stop) if include_zips else {}
    used_zip_digests: set[str] = set()
    disk_by_digest: dict[str, list[int]] = {}
    for i, fp in prints.items():
        disk_by_digest.setdefault(fp.digest, []).append(i)

    grouped_indices = group(prints)
    in_group: set[int] = {i for members in grouped_indices for i in members}

    for members in grouped_indices:
        files = _distinct([models[i] for i in members])
        digests = {prints[i].digest for i in members}
        for d in digests:
            if d in zip_by_digest:
                files.extend(zip_by_digest[d])
                used_zip_digests.add(d)
        if len(files) < 2:
            continue
        identical = len(digests) == 1
        report.groups.append(DuplicateGroup(sorted(files, key=lambda e: (e.size, str(e.path).lower())), identical))

    # Groupes supplémentaires créés uniquement par correspondance avec un ou plusieurs membres ZIP.
    for digest, z_files in zip_by_digest.items():
        if digest in used_zip_digests:
            continue
        disk_members = [models[i] for i in disk_by_digest.get(digest, ()) if i not in in_group]
        combined = _distinct(disk_members) + list(z_files)
        if len(combined) >= 2:
            report.groups.append(DuplicateGroup(sorted(combined, key=lambda e: (e.size, str(e.path).lower())), True))

    report.groups.sort(key=lambda g: -g.recoverable)
    return report
