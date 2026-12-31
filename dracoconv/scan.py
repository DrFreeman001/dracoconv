"""Recensement des fichiers 3D d'un dossier ou d'un disque. Lecture seule (mode Turbo NAS 2 phases)."""
from __future__ import annotations

import os
import threading
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .io.archive import ArchiveCache, default_archive_cache, list_models_with_crc
from .io.paths import long_path
from .io.sniff import MODEL_KINDS, FileKind, detect_kind, kind_from_name
from .storage import (
    NAS_TRAP_DIRS,
    detect_storage_tier,
    is_cloud_placeholder,
    is_symlink_or_junction,
)

DEFAULT_EXCLUDES = (
    "Windows",
    "$Recycle.Bin",
    "System Volume Information",
    "node_modules",
    "WinSxS",
) + NAS_TRAP_DIRS
_PROGRESS_EVERY = 200
_NAS_SCAN_WORKERS = 6


@dataclass(frozen=True)
class FileEntry:
    path: Path
    kind: FileKind
    size: int
    mtime: float
    archive_models: int = 0  # modèles STL/OBJ/PLY/3MF contenus dans un ZIP
    archive_drc: int = 0  # fichiers .drc contenus dans un ZIP


@dataclass
class ScanOptions:
    kinds: frozenset[FileKind] = frozenset(MODEL_KINDS | {FileKind.ZIP, FileKind.DRC})
    exclude_dirs: tuple[str, ...] = DEFAULT_EXCLUDES
    look_inside_zips: bool = True
    skip_cloud_placeholders: bool = True
    use_archive_cache: bool = True
    archive_cache_path: Path | None | bool = True


@dataclass
class Inventory:
    entries: list[FileEntry] = field(default_factory=list)
    ignored: Counter = field(default_factory=Counter)  # raison -> nombre
    # Carte des fichiers vus par dossier (normcase(abspath(dossier)) -> {nom_lower: mtime}) :
    # permet à build_plan() de vérifier les fichiers déjà convertis sans aucun os.stat() réseau.
    dir_files: dict[str, dict[str, float]] = field(default_factory=dict)

    def _select(self, kind: FileKind | None) -> list[FileEntry]:
        return self.entries if kind is None else [e for e in self.entries if e.kind is kind]

    def count(self, kind: FileKind | None = None) -> int:
        return len(self._select(kind))

    def total_bytes(self, kind: FileKind | None = None) -> int:
        return sum(e.size for e in self._select(kind))

    def by_kind(self) -> dict[FileKind, list[FileEntry]]:
        grouped: dict[FileKind, list[FileEntry]] = {}
        for entry in self.entries:
            grouped.setdefault(entry.kind, []).append(entry)
        return grouped


def _strip_long(path_text: str) -> str:
    if path_text.startswith("\\\\?\\") and not path_text.startswith("\\\\?\\UNC"):
        return path_text[4:]
    return path_text


def _walk_subtree(
    root: str,
    excluded: set[str],
    skip_cloud: bool,
    stop: threading.Event | None,
) -> tuple[list[tuple[str, int, float]], dict[str, dict[str, float]], Counter]:
    """Phase 1 purement métadonnées (scandir) : zéro ouverture de fichier."""
    found: list[tuple[str, int, float]] = []
    dir_files: dict[str, dict[str, float]] = {}
    ignored: Counter = Counter()
    pending = [root]
    while pending:
        if stop is not None and stop.is_set():
            break
        folder = pending.pop()
        try:
            with os.scandir(folder) as listing:
                items = list(listing)
        except OSError:
            ignored["access_denied"] += 1
            continue
        folder_key = os.path.normcase(os.path.abspath(_strip_long(folder)))
        siblings = dir_files.setdefault(folder_key, {})
        for item in items:
            try:
                if item.is_dir(follow_symlinks=False):
                    if item.name.lower() not in excluded and not is_symlink_or_junction(item):
                        pending.append(item.path)
                elif item.is_file(follow_symlinks=False):
                    st = item.stat(follow_symlinks=False)
                    siblings[item.name.lower()] = st.st_mtime
                    if skip_cloud and is_cloud_placeholder(st):
                        ignored["cloud_offline"] += 1
                        continue
                    found.append((item.path, st.st_size, st.st_mtime))
            except OSError:
                ignored["access_denied"] += 1
    return found, dir_files, ignored


def _walk_root(
    root_text: str,
    excluded: set[str],
    skip_cloud: bool,
    is_nas: bool,
    stop: threading.Event | None,
) -> tuple[list[tuple[str, int, float]], dict[str, dict[str, float]], Counter]:
    """Parcourt une racine ; parallélise les sous-dossiers de premier niveau sur NAS SMB."""
    if not is_nas:
        return _walk_subtree(root_text, excluded, skip_cloud, stop)
    try:
        with os.scandir(root_text) as listing:
            top_items = list(listing)
    except OSError:
        return [], {}, Counter({"access_denied": 1})

    found: list[tuple[str, int, float]] = []
    dir_files: dict[str, dict[str, float]] = {}
    ignored: Counter = Counter()
    folder_key = os.path.normcase(os.path.abspath(_strip_long(root_text)))
    siblings = dir_files.setdefault(folder_key, {})
    subdirs: list[str] = []

    for item in top_items:
        if stop is not None and stop.is_set():
            return found, dir_files, ignored
        try:
            if item.is_dir(follow_symlinks=False):
                if item.name.lower() not in excluded and not is_symlink_or_junction(item):
                    subdirs.append(item.path)
            elif item.is_file(follow_symlinks=False):
                st = item.stat(follow_symlinks=False)
                siblings[item.name.lower()] = st.st_mtime
                if skip_cloud and is_cloud_placeholder(st):
                    ignored["cloud_offline"] += 1
                    continue
                found.append((item.path, st.st_size, st.st_mtime))
        except OSError:
            ignored["access_denied"] += 1

    if len(subdirs) <= 1:
        for sub in subdirs:
            sub_found, sub_dirs, sub_ign = _walk_subtree(sub, excluded, skip_cloud, stop)
            found.extend(sub_found)
            for k, v in sub_dirs.items():
                dir_files.setdefault(k, {}).update(v)
            ignored.update(sub_ign)
        return found, dir_files, ignored

    with ThreadPoolExecutor(max_workers=min(_NAS_SCAN_WORKERS, len(subdirs))) as pool:
        futures = [pool.submit(_walk_subtree, sub, excluded, skip_cloud, stop) for sub in subdirs]
        for future in futures:
            sub_found, sub_dirs, sub_ign = future.result()
            found.extend(sub_found)
            for k, v in sub_dirs.items():
                dir_files.setdefault(k, {}).update(v)
            ignored.update(sub_ign)
    return found, dir_files, ignored


def _probe_candidate(
    path: Path,
    kind: FileKind,
    size: int,
    mtime: float,
    options: ScanOptions,
    cache: ArchiveCache | None,
) -> tuple[FileEntry | None, str | None]:
    """Phase 2 : sonde d'en-tête (.obj) ou Central Directory ZIP (avec cache SQLite WAL)."""
    if kind is FileKind.OBJ:
        kind = detect_kind(path)
        if kind is FileKind.COMPILER_OBJ:
            return None, "compiler_obj"
    if kind not in options.kinds:
        return None, None
    models = drc = 0
    if kind is FileKind.ZIP and options.look_inside_zips:
        listed = cache.get(path, size, mtime) if cache is not None else None
        if listed is None:
            try:
                listed = list_models_with_crc(path)
            except (zipfile.BadZipFile, OSError, NotImplementedError):
                return None, "unreadable"
            if cache is not None:
                cache.put(path, size, mtime, listed)
        models = sum(1 for _, k, _, _, _ in listed if k in MODEL_KINDS)
        drc = sum(1 for _, k, _, _, _ in listed if k is FileKind.DRC)
        if models == 0 and drc == 0:
            return None, "zip_without_models"
    return FileEntry(path, kind, size, mtime, models, drc), None


def scan(
    roots: Iterable[Path],
    options: ScanOptions | None = None,
    on_progress: Callable[[int], None] | None = None,
    stop: threading.Event | None = None,
) -> Inventory:
    """Recense les fichiers convertibles sous ``roots`` (fichiers ou dossiers) en 2 phases."""
    options = options or ScanOptions()
    excluded = {name.lower() for name in options.exclude_dirs}
    inventory = Inventory()
    # Un dossier et son sous-dossier peuvent être donnés ensemble : chaque fichier ne compte qu'une fois,
    # sinon il passerait pour son propre doublon.
    seen: set[str] = set()
    # Phase 1 : collecte pure métadonnées (aucun open() de fichier)
    direct_entries: list[FileEntry] = []
    to_probe: list[tuple[Path, FileKind, int, float]] = []
    any_nas = False

    for root in roots:
        if stop is not None and stop.is_set():
            break
        root_text = long_path(root)
        is_nas = detect_storage_tier(root) == "nas"
        any_nas = any_nas or is_nas
        if os.path.isfile(root_text):
            try:
                st = os.stat(root_text)
            except OSError:
                inventory.ignored["access_denied"] += 1
                continue
            parent_key = os.path.normcase(os.path.abspath(os.path.dirname(_strip_long(root_text))))
            inventory.dir_files.setdefault(parent_key, {})[os.path.basename(root_text).lower()] = st.st_mtime
            if options.skip_cloud_placeholders and is_cloud_placeholder(st):
                inventory.ignored["cloud_offline"] += 1
                continue
            files = [(root_text, st.st_size, st.st_mtime)]
        elif os.path.isdir(root_text):
            files, dir_files, ign = _walk_root(root_text, excluded, options.skip_cloud_placeholders, is_nas, stop)
            inventory.ignored.update(ign)
            for k, v in dir_files.items():
                inventory.dir_files.setdefault(k, {}).update(v)
        else:
            inventory.ignored["access_denied"] += 1
            continue

        for path_text, size, mtime in files:
            if stop is not None and stop.is_set():
                break
            key = os.path.normcase(path_text.removeprefix("\\\\?\\"))
            if key in seen:
                continue
            seen.add(key)
            kind = kind_from_name(os.path.basename(path_text))
            if kind is FileKind.UNKNOWN:
                continue
            if kind is FileKind.GCODE_3MF:
                inventory.ignored["gcode_3mf"] += 1
                continue
            if kind not in options.kinds:
                continue
            path = Path(_strip_long(path_text))
            if kind is FileKind.OBJ or (kind is FileKind.ZIP and options.look_inside_zips):
                to_probe.append((path, kind, size, mtime))
            else:
                direct_entries.append(FileEntry(path, kind, size, mtime))
                if on_progress is not None and len(direct_entries) % _PROGRESS_EVERY == 0:
                    on_progress(len(direct_entries))

    inventory.entries.extend(direct_entries)

    # Phase 2 : sondes différées (.obj 96 octets et .zip avec cache SQLite WAL)
    if to_probe and not (stop is not None and stop.is_set()):
        cache: ArchiveCache | None = None
        if options.use_archive_cache and options.look_inside_zips:
            cache_path = default_archive_cache() if options.archive_cache_path is True else (
                options.archive_cache_path or None
            )
            cache = ArchiveCache(cache_path)
        try:
            if any_nas and len(to_probe) >= 4:
                with ThreadPoolExecutor(max_workers=min(_NAS_SCAN_WORKERS, len(to_probe))) as pool:
                    futures = [
                        pool.submit(_probe_candidate, p, k, sz, mt, options, cache)
                        for p, k, sz, mt in to_probe
                    ]
                    for future in futures:
                        if stop is not None and stop.is_set():
                            break
                        entry, ign_reason = future.result()
                        if ign_reason:
                            inventory.ignored[ign_reason] += 1
                        elif entry is not None:
                            inventory.entries.append(entry)
                            if on_progress is not None and len(inventory.entries) % _PROGRESS_EVERY == 0:
                                on_progress(len(inventory.entries))
            else:
                for p, k, sz, mt in to_probe:
                    if stop is not None and stop.is_set():
                        break
                    entry, ign_reason = _probe_candidate(p, k, sz, mt, options, cache)
                    if ign_reason:
                        inventory.ignored[ign_reason] += 1
                    elif entry is not None:
                        inventory.entries.append(entry)
                        if on_progress is not None and len(inventory.entries) % _PROGRESS_EVERY == 0:
                            on_progress(len(inventory.entries))
        finally:
            if cache is not None:
                cache.close()

    inventory.entries.sort(key=lambda e: str(e.path).lower())
    if on_progress is not None:
        on_progress(len(inventory.entries))
    return inventory
