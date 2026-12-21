"""Une seule fenêtre, même ouverte sans fichier, et aucun verrou oublié (BUG-DC-02 et BUG-DC-05)."""
import os
import threading
import uuid
from pathlib import Path

import pytest

from dracoconv.gui import launch
from dracoconv.gui.launch import Channel, claim_or_forward

pytestmark = pytest.mark.skipif(os.name != "nt", reason="mutex et tubes nommés de Windows")


@pytest.fixture
def kind():
    return "test-" + uuid.uuid4().hex


def elsewhere(function, *args, **kwargs):
    """Exécute dans un autre fil : Windows laisse un même fil reprendre un mutex qu'il tient déjà."""
    result = []
    thread = threading.Thread(target=lambda: result.append(function(*args, **kwargs)))
    thread.start()
    thread.join(20)
    assert result, "pas de réponse"
    return result[0]


def mutex_exists(kind):
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.restype = ctypes.c_void_p
    kernel.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenMutexW(0x00100000, False, launch._names(kind)[0])
    if handle:
        kernel.CloseHandle(handle)
    return bool(handle)


def test_window_opened_without_files_receives_later_files(kind):
    channel = claim_or_forward(None, [], kind=kind)
    assert isinstance(channel, Channel)
    try:
        assert elsewhere(claim_or_forward, "encode", [Path("a.stl")], kind=kind) is True
        assert channel.requests.get(timeout=5) == ("encode", [Path("a.stl")])
    finally:
        channel.close()


def test_second_plain_launch_asks_the_first_to_come_forward(kind):
    channel = claim_or_forward(None, [], kind=kind)
    try:
        assert elsewhere(claim_or_forward, None, [], kind=kind) is True
        assert channel.requests.get(timeout=5) == (launch.FOCUS, [])
    finally:
        channel.close()


def test_closing_the_window_frees_the_place_at_once(kind):
    claim_or_forward(None, [Path("a.stl")], kind=kind).close()
    assert not mutex_exists(kind)


def test_no_handle_left_when_the_pipe_cannot_open(kind, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("tube occupé")

    monkeypatch.setattr(launch, "Listener", refuse)
    assert claim_or_forward(None, [Path("a.stl")], kind=kind) is None
    assert not mutex_exists(kind)


def test_no_handle_left_after_forwarding_or_giving_up(kind, monkeypatch):
    first = claim_or_forward(None, [Path("b.stl")], kind=kind)
    try:
        assert elsewhere(claim_or_forward, None, [Path("a.stl")], kind=kind) is True
        monkeypatch.setattr(launch, "forward", lambda *_args: False)
        assert elsewhere(claim_or_forward, None, [Path("a.stl")], wait_s=0.1, kind=kind) is None
    finally:
        first.close()
    assert not mutex_exists(kind)  # le nom ne disparaît que si plus aucun handle n'est ouvert


def test_focus_request_raises_the_window(qtbot, monkeypatch):
    from dracoconv.gui.app import handle_request
    from dracoconv.gui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    calls = []
    monkeypatch.setattr(window, "bring_to_front", lambda: calls.append("devant"))
    monkeypatch.setattr(window, "open_paths", lambda paths, direction=None: calls.append((paths, direction)))
    handle_request(window, launch.FOCUS, [])
    handle_request(window, "decode", [Path("a.drc")])
    assert calls == ["devant", ([Path("a.drc")], "decode")]


def test_gui_command_does_not_open_a_path_named_gui(monkeypatch):
    import dracoconv.gui.app
    from dracoconv.cli import main

    received = []
    monkeypatch.setattr(dracoconv.gui.app, "main", lambda argv=None: received.append(argv) or 0)
    assert main(["gui"]) == 0 and received == [[]]
