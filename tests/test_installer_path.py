"""Retrait du dossier de dracoconv du PATH à la désinstallation (BUG-DC-04).

Le vrai code Pascal de l'installeur est compilé dans un programme de test qui s'arrête avant toute
installation : il écrit ses résultats dans un fichier et ne touche ni au registre ni au disque.
"""
import os
import subprocess
from pathlib import Path

import pytest

INSTALLER = Path(__file__).parents[1] / "tools" / "installer"
DIR = r"C:\Apps\dracoconv"
CASES = [
    (rf"C:\a;{DIR};C:\b", r"C:\a;C:\b"),
    (rf"{DIR};C:\a", r"C:\a"),  # première entrée : l'ancienne version la laissait
    (rf"C:\a;{DIR}", r"C:\a"),
    (rf"C:\a;{DIR}-outils;C:\b", None),  # même début : l'ancienne version la tronquait
    (rf"C:\a;{DIR}\bin;{DIR}", rf"C:\a;{DIR}\bin"),
    (rf"C:\a;{DIR.upper()}\;C:\b", r"C:\a;C:\b"),
    (rf"{DIR};C:\a;{DIR}", r"C:\a"),
    (r"C:\a;;%USERPROFILE%\bin;", None),
    (DIR, ""),
    ("", None),
]


def _iscc():
    places = (Path(os.environ.get(name, "")) / "Inno Setup 6" / "ISCC.exe"
              for name in ("ProgramFiles(x86)", "ProgramFiles"))
    # conftest remplace LOCALAPPDATA par un dossier temporaire : partir du profil.
    user = Path(os.environ.get("USERPROFILE", "")) / "AppData/Local/Programs/Inno Setup 6/ISCC.exe"
    return next((p for p in (user, *places) if p.is_file()), None)


@pytest.mark.skipif(_iscc() is None, reason="Inno Setup 6 absent")
def test_path_entry_is_removed_exactly(tmp_path):
    calls = "\n".join(f"  Check('{paths}');" for paths, _ in CASES)
    script = tmp_path / "essai.iss"
    script.write_text(f"""[Setup]
AppName=essai
AppVersion=1
DefaultDirName={{tmp}}
PrivilegesRequired=lowest
Uninstallable=no
OutputDir={tmp_path}
OutputBaseFilename=essai

[Code]
#include "{INSTALLER / 'path.pas'}"

procedure Check(const Paths: string);
var
  Found: Boolean;
  Text: string;
begin
  Text := WithoutPathEntry(Paths, '{DIR}', Found);
  if Found then Text := 'oui|' + Text else Text := 'non|' + Text;
  SaveStringToFile('{tmp_path / 'resultat.txt'}', Text + #13#10, True);
end;

function InitializeSetup(): Boolean;
begin
{calls}
  Result := False;
end;
""", encoding="utf-8-sig")
    built = subprocess.run([str(_iscc()), "/Qp", str(script)], capture_output=True, text=True, timeout=120)
    assert built.returncode == 0, built.stdout + built.stderr
    subprocess.run([str(tmp_path / "essai.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES"], timeout=60)
    lines = (tmp_path / "resultat.txt").read_text(encoding="utf-8").splitlines()
    assert lines == [f"non|{paths}" if expected is None else f"oui|{expected}" for paths, expected in CASES]
