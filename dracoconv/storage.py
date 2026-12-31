"""Détection du type de stockage (local, NAS/SMB, amovible), placeholders Cloud et accès disque borné."""
from __future__ import annotations

import ctypes
import os
import shutil
import threading
from pathlib import Path

# Attributs Windows des fichiers Cloud non téléchargés (OneDrive, Synology Drive, Google Drive…) :
# FILE_ATTRIBUTE_OFFLINE (0x1000) | FILE_ATTRIBUTE_RECALL_ON_OPEN (0x40000) | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS (0x400000)
WIN_CLOUD_PLACEHOLDER_MASK = 0x00441000
REPARSE_POINT_ATTR = 0x0400

_DRIVE_REMOVABLE = 2
_DRIVE_REMOTE = 4

#: Dossiers techniques / métadonnées NAS (Synology, QNAP, TrueNAS, Unraid, Samba macOS) à ignorer.
NAS_TRAP_DIRS: tuple[str, ...] = (
    "@eaDir",
    "#recycle",
    "#snapshot",
    ".@__thumb",
    ".zfs",
    ".streams",
    ".DS_Store",
    ".Spotlight-V100",
    ".Trashes",
    "appdata",
)

_tier_lock = threading.Lock()
_tier_cache: dict[str, str] = {}


def _strip_extended_prefix(raw: str) -> tuple[str, bool]:
    """Retourne (chemin_normalisé, est_unc) en distinguant \\\\?\\C:\\... de \\\\?\\UNC\\..."""
    s = str(raw or "").strip()
    low = s.lower()
    if low.startswith("\\\\?\\unc\\") or low.startswith("//?/unc/"):
        return "\\\\" + s[8:], True
    if low.startswith("\\\\?\\") or low.startswith("//?/"):
        stripped = s[4:]
        return stripped, stripped.startswith("\\\\") or stripped.startswith("//")
    return s, s.startswith("\\\\") or s.startswith("//")


def _win32_drive_type(root: str) -> int:
    if os.name != "nt":
        return 3
    try:
        return int(ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)))
    except Exception:
        return 3


def detect_storage_tier(path: Path | str) -> str:
    """Classe un chemin en 'nas', 'removable' ou 'local' (mis en cache par lecteur/partage)."""
    norm, is_unc = _strip_extended_prefix(str(path))
    if is_unc:
        return "nas"
    if os.name == "nt":
        if len(norm) >= 2 and norm[1] == ":":
            root = f"{norm[0].upper()}:\\"
        else:
            abs_p = os.path.abspath(norm)
            if abs_p.startswith("\\\\"):
                return "nas"
            root = f"{abs_p[0].upper()}:\\" if len(abs_p) >= 2 and abs_p[1] == ":" else ""
        if root:
            with _tier_lock:
                cached = _tier_cache.get(root)
            if cached is not None:
                return cached
            dtype = _win32_drive_type(root)
            tier = "nas" if dtype == _DRIVE_REMOTE else ("removable" if dtype == _DRIVE_REMOVABLE else "local")
            with _tier_lock:
                _tier_cache[root] = tier
            return tier
    return "local"


def is_cloud_placeholder(st: os.stat_result) -> bool:
    """Vrai si le fichier est un placeholder Cloud hors-ligne dont la lecture déclencherait un téléchargement."""
    return bool(getattr(st, "st_file_attributes", 0) & WIN_CLOUD_PLACEHOLDER_MASK)


def is_symlink_or_junction(item: os.DirEntry) -> bool:
    """Vrai si l'entrée est un lien symbolique POSIX/Windows ou une jonction NTFS (reparse point)."""
    try:
        if item.is_symlink():
            return True
    except OSError:
        return True
    isj = getattr(os.path, "isjunction", None)
    if callable(isj):
        try:
            if isj(item.path):
                return True
        except OSError:
            return True
    if os.name == "nt":
        try:
            st = item.stat(follow_symlinks=False)
            if getattr(st, "st_file_attributes", 0) & REPARSE_POINT_ATTR:
                return True
        except OSError:
            return True
    return False


def safe_disk_usage(folder: Path, timeout_s: float = 0.4) -> tuple[int, int, int] | None:
    """Interroge shutil.disk_usage avec délai borné pour ne jamais figer l'interface sur un NAS hors-ligne."""
    result: list[tuple[int, int, int]] = []

    def _probe() -> None:
        try:
            usage = shutil.disk_usage(folder)
            result.append((int(usage.total), int(usage.used), int(usage.free)))
        except OSError:
            pass

    thread = threading.Thread(target=_probe, daemon=True)
    thread.start()
    thread.join(timeout=timeout_s)
    return result[0] if result else None
