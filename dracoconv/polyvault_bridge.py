"""Pont d'intégration léger entre DracoConv et PolyVault 3D (Phase 3)."""
from __future__ import annotations

import os
import subprocess
import sys
import urllib.request
import webbrowser
from collections.abc import Sequence
from pathlib import Path


def find_polyvault_entrypoint() -> Path | None:
    """Localise PolyVault3D.exe (installé) ou polyvault.py (sources) sur le poste."""
    candidates: list[Path] = []
    env_home = os.environ.get("POLYVAULT3D_HOME", "").strip()
    if env_home:
        home = Path(env_home)
        candidates.append(home / "PolyVault3D.exe")
        candidates.append(home / "polyvault.py")
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        programs = Path(local_app) / "Programs"
        candidates.append(programs / "PolyVault3D" / "PolyVault3D.exe")
        candidates.append(programs / "PolyVault3D-Radiology" / "PolyVault3D.exe")
        candidates.append(programs / "PolyVault3D" / "polyvault.py")
    repo_parent = Path(__file__).resolve().parent.parent.parent
    candidates.append(repo_parent / "polyvault-3d" / "polyvault.py")

    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def is_polyvault_running(base_url: str = "http://127.0.0.1:8765", *, timeout: float = 0.5) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/api/scan/status", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def probe_polyvault_status(base_url: str = "http://127.0.0.1:8765") -> dict[str, object]:
    """Vérifie de façon non bloquante si PolyVault 3D est installé et si Studio répond."""
    entry = find_polyvault_entrypoint()
    running = is_polyvault_running(base_url, timeout=0.5)
    return {
        "installed": entry is not None,
        "running": running,
        "entrypoint": str(entry) if entry is not None else None,
    }


def open_in_polyvault(paths: Sequence[Path] | None = None, *, dry_run: bool = False) -> dict[str, object]:
    """Ouvre un fichier ou dossier 3D dans PolyVault 3D via --open-path ou le serveur local."""
    entry = find_polyvault_entrypoint()
    target = Path(paths[0]).resolve() if paths else None
    if entry is not None:
        if entry.suffix.lower() == ".exe":
            cmd = [str(entry)]
        else:
            cmd = [sys.executable, str(entry)]
        if target is not None:
            cmd.extend(["--open-path", str(target)])
        if not dry_run:
            subprocess.Popen(cmd)
        return {"ok": True, "mode": "cli", "command": cmd}
    if is_polyvault_running():
        url = "http://127.0.0.1:8765/#view=models"
        if not dry_run:
            webbrowser.open(url)
        return {"ok": True, "mode": "browser", "url": url}
    return {"ok": False, "reason": "polyvault_not_found"}
