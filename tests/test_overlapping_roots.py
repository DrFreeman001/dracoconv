"""Un dossier et l'un de ses sous-dossiers donnés ensemble : chaque fichier ne compte qu'une fois.

Sans cela, un fichier unique passe pour son propre doublon et « Garder le plus petit » coche son seul exemplaire.
"""
from pathlib import Path

import pytest

from dracoconv.duplicates import find_duplicates
from dracoconv.scan import scan

_STL = ("solid c\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\n"
        "endloop\nendfacet\nendsolid c\n")


def _tree(tmp_path: Path) -> tuple[Path, Path]:
    folder = tmp_path / "Figurines"
    folder.mkdir()
    file = folder / "unique.stl"
    file.write_text(_STL)
    return folder, file


def test_nested_folders_list_each_file_once(tmp_path):
    folder, file = _tree(tmp_path)
    for roots in ([tmp_path, folder], [folder, tmp_path], [folder, file], [folder, folder]):
        assert [e.path for e in scan(roots).entries] == [file]


def test_other_spellings_of_the_same_folder(tmp_path):
    folder, _ = _tree(tmp_path)
    assert scan([folder, Path(str(folder).upper())]).count() == 1
    assert scan([folder, folder / ".." / folder.name]).count() == 1


def test_a_unique_file_is_never_its_own_duplicate(tmp_path):
    folder, _ = _tree(tmp_path)
    assert find_duplicates(scan([tmp_path, folder]).entries, cache_path=None).groups == []


def test_a_junction_does_not_make_duplicates(tmp_path):
    winapi = pytest.importorskip("_winapi")
    folder, _ = _tree(tmp_path)
    winapi.CreateJunction(str(folder), str(tmp_path / "Raccourci"))
    assert find_duplicates(scan([tmp_path]).entries, cache_path=None).groups == []


def test_real_copies_are_still_found(tmp_path):
    folder, _ = _tree(tmp_path)
    (tmp_path / "copie.stl").write_text(_STL)
    groups = find_duplicates(scan([tmp_path, folder]).entries, cache_path=None).groups
    assert len(groups) == 1 and len(groups[0].files) == 2
