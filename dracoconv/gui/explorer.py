"""Montrer un fichier dans l'Explorateur de Windows."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def reveal(path: Path | str) -> None:
    """Ouvre le dossier du fichier, fichier sélectionné. Sans effet hors de Windows."""
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
