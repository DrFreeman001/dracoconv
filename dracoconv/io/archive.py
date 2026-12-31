"""Archives ZIP : inventaire sans extraction, cache SQLite WAL, CRC-32 et réécriture entrée par entrée."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable

from ..config import data_dir
from ..storage import detect_storage_tier
from .paths import long_path
from .sniff import MODEL_KINDS, FileKind, kind_from_name

_LISTED = MODEL_KINDS | {FileKind.DRC}
_ENCRYPTED_FLAG = 0x1
_ARCHIVE_CACHE_VERSION = 1
_COPY_CHUNK_BYTES = 1 << 20  # 1 Mio aligné SMB3


def list_models_with_crc(zip_path: Path) -> list[tuple[str, FileKind, int, int, int]]:
    """Modèles et .drc d'une archive : nom, type, taille décompressée, taille compressée, CRC-32.

    Lit uniquement le Central Directory sans rien décompresser.
    Lève ``zipfile.BadZipFile`` ou ``OSError`` si l'archive est illisible.
    """
    found: list[tuple[str, FileKind, int, int, int]] = []
    with zipfile.ZipFile(long_path(zip_path)) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            kind = kind_from_name(info.filename)
            if kind in _LISTED:
                found.append((info.filename, kind, info.file_size, info.compress_size, info.CRC & 0xFFFFFFFF))
    return found


def list_models(zip_path: Path) -> list[tuple[str, FileKind, int, int]]:
    """Modèles et fichiers .drc d'une archive : nom, type, taille décompressée, taille compressée.

    Lève ``zipfile.BadZipFile`` ou ``OSError`` si l'archive est illisible.
    """
    return [(name, kind, fsize, csize) for name, kind, fsize, csize, _ in list_models_with_crc(zip_path)]


def default_archive_cache() -> Path:
    return data_dir() / "archives_cache.sqlite"


class ArchiveCache:
    """Cache SQLite WAL du contenu des archives ZIP (par chemin, taille et date de modification)."""

    def __init__(self, path: Path | None):
        self._db: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self._pending: list[tuple[str, int, float, int, str]] = []
        if path is None:
            return
        try:
            os.makedirs(long_path(Path(path).parent), exist_ok=True)
            self._db = sqlite3.connect(str(path), check_same_thread=False)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS zips ("
                "path TEXT PRIMARY KEY, size INTEGER, mtime REAL, version INTEGER, entries_json TEXT)"
            )
            self._db.commit()
        except sqlite3.Error:
            self._db = None

    def get(self, zip_path: Path, size: int, mtime: float) -> list[tuple[str, FileKind, int, int, int]] | None:
        if self._db is None:
            return None
        key = os.path.normcase(str(zip_path))
        with self._lock:
            row = self._db.execute(
                "SELECT size, mtime, version, entries_json FROM zips WHERE path = ?",
                (key,),
            ).fetchone()
        if row is None or row[0] != size or row[1] != mtime or row[2] != _ARCHIVE_CACHE_VERSION:
            return None
        try:
            raw = json.loads(row[3])
            return [(str(n), FileKind(k), int(fs), int(cs), int(crc)) for n, k, fs, cs, crc in raw]
        except (ValueError, TypeError):
            return None

    def put(
        self,
        zip_path: Path,
        size: int,
        mtime: float,
        entries: list[tuple[str, FileKind, int, int, int]],
    ) -> None:
        if self._db is None:
            return
        key = os.path.normcase(str(zip_path))
        payload = json.dumps([[n, k.value, fs, cs, crc] for n, k, fs, cs, crc in entries])
        with self._lock:
            self._pending.append((key, size, mtime, _ARCHIVE_CACHE_VERSION, payload))
            if len(self._pending) >= 200:
                self._flush_locked()

    def _flush_locked(self) -> None:
        if self._db is None or not self._pending:
            return
        try:
            self._db.executemany("INSERT OR REPLACE INTO zips VALUES (?, ?, ?, ?, ?)", self._pending)
            self._db.commit()
        except sqlite3.Error:
            pass
        self._pending.clear()

    def close(self) -> None:
        with self._lock:
            self._flush_locked()
            if self._db is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None


def stream_zip_members_blake2b(
    zip_path: Path,
    members: list[str],
    *,
    digest_size: int = 16,
    stop: threading.Event | None = None,
) -> dict[str, str]:
    """Calcule l'empreinte BLAKE2b en streaming (blocs de 1 Mio) d'entrées ZIP sans fichier temporaire."""
    out: dict[str, str] = {}
    if not members:
        return out
    try:
        with zipfile.ZipFile(long_path(zip_path)) as archive:
            for member in members:
                if stop is not None and stop.is_set():
                    break
                try:
                    hasher = hashlib.blake2b(digest_size=digest_size)
                    with archive.open(member, "r") as stream:
                        while True:
                            if stop is not None and stop.is_set():
                                return out
                            chunk = stream.read(_COPY_CHUNK_BYTES)
                            if not chunk:
                                break
                            hasher.update(chunk)
                    out[member] = hasher.hexdigest()
                except (KeyError, zipfile.BadZipFile, OSError, RuntimeError):
                    continue
    except (zipfile.BadZipFile, OSError):
        pass
    return out


class EncryptedZipError(Exception):
    """Archive protégée par mot de passe."""


@dataclass
class ZipReport:
    converted: int = 0
    copied: int = 0
    skipped: dict[str, str] = field(default_factory=dict)  # nom de l'entrée -> raison


def is_unsafe_name(name: str) -> bool:
    """Vrai si l'entrée sortirait du dossier de destination une fois extraite."""
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) > 1 and normalized[1] == ":"):
        return True
    return ".." in normalized.split("/")


def _copy_info(info: zipfile.ZipInfo, name: str) -> zipfile.ZipInfo:
    entry = zipfile.ZipInfo(name, date_time=info.date_time)
    entry.external_attr = info.external_attr
    return entry


def _copy_streamed(src_path: str, dst_path: str) -> None:
    with open(src_path, "rb") as fin, open(dst_path, "wb") as fout:
        while True:
            chunk = fin.read(_COPY_CHUNK_BYTES)
            if not chunk:
                break
            fout.write(chunk)
        try:
            fout.flush()
            os.fsync(fout.fileno())
        except (AttributeError, OSError, ValueError):
            pass


def rewrite_zip(src: Path, dst: Path, transform: Callable[[str, bytes], "tuple[str, bytes] | None"]) -> ZipReport:
    """Recopie ``src`` vers ``dst`` en passant chaque fichier par ``transform``.

    ``transform(nom, contenu)`` rend ``(nouveau nom, nouveau contenu)`` pour une entrée convertie,
    ou ``None`` pour la recopier telle quelle. ``dst`` est écrit en ``.part`` puis renommé ;
    il n'est pas créé si aucune entrée n'a été convertie. ``src`` n'est jamais modifié.
    Sur un partage NAS, l'archive est assemblée en local puis transférée par blocs de 1 Mio.
    """
    src, dst = Path(src), Path(dst)
    if os.path.lexists(long_path(dst)):
        raise FileExistsError(str(dst))
    report = ZipReport()
    part = dst.with_name(dst.name + ".part")
    use_local_spool = detect_storage_tier(dst.parent) == "nas"
    local_spool: Path | None = None
    if use_local_spool:
        fd, spool_name = tempfile.mkstemp(prefix="dracoconv_", suffix=".zip.part")
        os.close(fd)
        local_spool = Path(spool_name)
    write_target = long_path(local_spool) if local_spool is not None else long_path(part)
    try:
        with zipfile.ZipFile(long_path(src)) as source:
            infos = source.infolist()
            if any(info.flag_bits & _ENCRYPTED_FLAG for info in infos):
                raise EncryptedZipError(str(src))
            original_names = {info.filename for info in infos}
            used: set[str] = set()
            if not use_local_spool:
                os.makedirs(long_path(dst.parent), exist_ok=True)
            with zipfile.ZipFile(write_target, "w", zipfile.ZIP_DEFLATED) as target:
                for info in infos:
                    name = info.filename
                    if is_unsafe_name(name):
                        report.skipped[name] = "unsafe_zip_entry"
                        continue
                    if info.is_dir():
                        target.writestr(_copy_info(info, name), b"")
                        continue
                    data = source.read(info)
                    converted = None
                    if name.lower().endswith(".zip"):
                        report.skipped[name] = "nested_zip"  # recopiée telle quelle
                    else:
                        converted = transform(name, data)
                    if converted is None:
                        stored = info.compress_type == zipfile.ZIP_STORED
                        target.writestr(
                            _copy_info(info, name), data,
                            compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED,
                        )
                        used.add(name)
                        if name not in report.skipped:
                            report.copied += 1
                        continue
                    new_name, new_data = converted
                    if new_name in used or (new_name in original_names and new_name != name):
                        new_name = name + PurePosixPath(new_name).suffix  # modele.stl.drc
                    # Contenu déjà compressé : le stocker tel quel évite un travail inutile.
                    target.writestr(_copy_info(info, new_name), new_data, compress_type=zipfile.ZIP_STORED)
                    used.add(new_name)
                    report.converted += 1
        if report.converted == 0:
            try:
                os.remove(write_target)
            except OSError:
                pass
            return report
        if local_spool is not None:
            os.makedirs(long_path(dst.parent), exist_ok=True)
            _copy_streamed(long_path(local_spool), long_path(part))
        os.rename(long_path(part), long_path(dst))
    except BaseException:
        try:
            os.remove(long_path(part))
        except OSError:
            pass
        raise
    finally:
        if local_spool is not None:
            try:
                os.remove(long_path(local_spool))
            except OSError:
                pass
    return report
