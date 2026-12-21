"""Ouverture de la fenêtre sur des fichiers donnés, avec une seule fenêtre pour toute une sélection.

Le clic droit de l'Explorateur lance un processus par fichier sélectionné. Le premier devient la fenêtre ;
les suivants lui transmettent leur chemin par un tube nommé local, puis s'arrêtent sans charger Qt.
"""
from __future__ import annotations

import getpass
import hashlib
import os
import queue
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from pathlib import Path

DIRECTIONS = ("encode", "decode")
#: Demande d'ouverture dans le trancheur (clic droit sur des .drc), sans fenêtre de dracoconv.
SLICER = "slicer"
#: Lancement sans fichier alors qu'une fenêtre est ouverte : la ramener devant.
FOCUS = "focus"
_FOCUS_WAIT_S = 5.0
_DRACO = ".drc"


def parse(argv: list[str]) -> tuple[str | None, list[Path]]:
    """Lit « [--encode|--decode|--slicer] chemins... » ; le sens est None s'il n'est pas donné."""
    direction, paths = None, []
    for arg in argv:
        if arg in ("--encode", "--decode", "--slicer", "--watch"):
            direction = arg[2:]
        elif arg:
            paths.append(Path(arg))
    return direction, paths


def infer_direction(paths: list[Path]) -> str:
    """Décoder seulement si tous les chemins sont des fichiers .drc ; sinon encoder."""
    paths = [Path(p) for p in paths]
    files = [p for p in paths if p.suffix.lower() == _DRACO]
    return "decode" if paths and len(files) == len(paths) else "encode"


def _names(kind: str = "gui") -> tuple[str, str, bytes]:
    user = hashlib.sha256(getpass.getuser().encode("utf-8")).hexdigest()[:16]
    key = f"dracoconv-{user}" if kind == "gui" else f"dracoconv-{kind}-{user}"
    return f"Local\\dracoconv-{kind}-{user}", rf"\\.\pipe\dracoconv-{kind}-{user}", key.encode()


class _Mutex:
    """Mutex nommé de Windows, libéré et fermé par ``close`` quel que soit le chemin de sortie."""

    def __init__(self, name: str):
        import ctypes

        self._kernel = kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        self._owned = False
        self._handle = kernel.CreateMutexW(None, False, name)
        if not self._handle:
            raise OSError(ctypes.get_last_error(), "CreateMutexW")

    def acquire(self) -> bool:
        # 0 : acquis ; 0x80 : abandonné par une fenêtre qui a disparu sans le rendre.
        if not self._owned:
            self._owned = self._kernel.WaitForSingleObject(self._handle, 0) in (0, 0x80)
        return self._owned

    def close(self) -> None:
        if self._handle:
            if self._owned:
                self._kernel.ReleaseMutex(self._handle)  # sans effet depuis un autre fil ; CloseHandle suffit alors
            self._kernel.CloseHandle(self._handle)
            self._handle, self._owned = None, False


class Channel:
    """Côté fenêtre : reçoit les demandes des autres lancements dans une file lue par Qt.

    ``mutex``, s'il est donné, est tenu aussi longtemps que le canal est ouvert.
    """

    def __init__(self, address: str, authkey: bytes, mutex: _Mutex | None = None):
        self.requests: queue.Queue[tuple[str | None, list[Path]]] = queue.Queue()
        self._closed = False
        self._listener = Listener(address, family="AF_PIPE", authkey=authkey)
        self._mutex = mutex
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while not self._closed:
            try:
                with self._listener.accept() as connection:
                    direction, paths = connection.recv()
                    if direction in DIRECTIONS or direction in (None, SLICER, FOCUS):
                        self.requests.put((direction, [Path(p) for p in paths]))
            except (OSError, EOFError, ValueError, TypeError, AuthenticationError):
                time.sleep(0.05)

    def close(self) -> None:
        self._closed = True
        self._listener.close()
        if self._mutex is not None:
            self._mutex.close()


def forward(address: str, authkey: bytes, direction: str | None, paths: list[Path]) -> bool:
    try:
        with Client(address, family="AF_PIPE", authkey=authkey) as connection:
            connection.send((direction, [str(p) for p in paths]))
        return True
    except (OSError, EOFError, AuthenticationError):
        return False


def _let_other_window_come_forward() -> None:
    """Windows refuse à une fenêtre de passer devant sans l'accord du programme que l'utilisateur vient de lancer."""
    try:
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
    except (AttributeError, OSError):
        pass


def claim_or_forward(direction: str | None, paths: list[Path], wait_s: float | None = None,
                     kind: str = "gui") -> Channel | None | bool:
    """Devient la fenêtre principale (renvoie un Channel), ou transmet à elle (renvoie True).

    Sans chemins, la demande transmise est « viens devant ». Renvoie None hors Windows, ou si la fenêtre en
    place ne répond pas : le programme s'ouvre alors sans coordination.
    ``kind`` sépare les canaux : la fenêtre (« gui ») et l'ouverture dans le trancheur (« slicer »).
    """
    if os.name != "nt":
        return None
    if not paths:
        direction = FOCUS
    if wait_s is None:
        wait_s = 15.0 if paths else _FOCUS_WAIT_S
    mutex_name, address, authkey = _names(kind)
    try:
        mutex = _Mutex(mutex_name)
    except OSError:
        return None
    channel = None
    try:
        deadline = time.monotonic() + wait_s
        while True:
            if mutex.acquire():
                try:
                    channel = Channel(address, authkey, mutex)
                except OSError:
                    return None
                return channel
            _let_other_window_come_forward()
            if forward(address, authkey, direction, paths):
                return True
            if time.monotonic() > deadline:
                return None
            time.sleep(0.1)
    finally:
        if channel is None:  # le mutex n'a pas trouvé de propriétaire : ne rien laisser derrière soi
            mutex.close()
