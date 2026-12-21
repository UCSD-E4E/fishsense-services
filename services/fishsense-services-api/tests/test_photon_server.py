"""The stand-in geocoder (`photon_server`) must end with its `with` block.

2026-12-20: main's CI went red twice ("format and tests", exit 134) after
every unit test had passed. `test_a_slow_geocoder_is_unavailable` hangs the
server for 1 s against a 0.2 s client timeout; `shutdown()` did not wait for
the request thread, which woke after the test, wrote to the closed socket and
printed a BrokenPipeError traceback (6 of 20 local unit runs). When that
print was still holding stderr as the interpreter shut down, Python aborted
("could not acquire lock for <stderr> at interpreter shutdown").
"""

import threading
import time
import urllib.error
import urllib.request

import pytest

from photon_server import PhotonServer


def _request_threads() -> set[threading.Thread]:
    return {t for t in threading.enumerate() if "process_request" in t.name}


def test_a_hung_request_ends_with_the_server(capsys):
    before = _request_threads()
    with PhotonServer() as photon:
        photon.delay_seconds = 5.0
        with pytest.raises((urllib.error.URLError, TimeoutError)):
            urllib.request.urlopen(
                f"{photon.base_url}/reverse?lat=0&lon=0", timeout=0.2
            )
        leaving = time.monotonic()

    assert time.monotonic() - leaving < 2.0, "the server waited out the hang"
    assert _request_threads() - before == set(), "a request outlived the server"
    assert "Traceback" not in capsys.readouterr().err
