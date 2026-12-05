"""The browser sign-in with the real OAuth library and its local server (nothing leaves the machine)."""

import threading

import pytest

pytest.importorskip("google_auth_oauthlib")
from google_auth_oauthlib.flow import InstalledAppFlow

from sheetmusic.drive import client

CONFIG = {"installed": {"client_id": "id", "client_secret": "s", "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}}


def run(signin):
    result = []

    def work():
        try:
            result.append(client._run_flow(InstalledAppFlow.from_client_config(CONFIG, client.SCOPES), signin))
        except Exception as exc:
            result.append(exc)
    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t, result


def test_a_waiting_sign_in_can_be_cancelled():
    seen = threading.Event()
    urls = []
    signin = client.SignIn(lambda url: (urls.append(url), seen.set()), timeout=60)
    t, result = run(signin)
    assert seen.wait(5) and urls[0].startswith("https://accounts.google.com/")
    signin.cancel()
    t.join(10)
    assert not t.is_alive() and isinstance(result[0], client.SignInCancelled)


def test_cancelled_before_the_address_is_known():
    signin = client.SignIn(lambda url: None)
    signin.cancel()
    t, result = run(signin)
    t.join(10)
    assert isinstance(result[0], client.SignInCancelled)


def test_an_unanswered_sign_in_times_out():
    t, result = run(client.SignIn(lambda url: None, timeout=1))
    t.join(10)
    assert isinstance(result[0], client.SignInFailed) and "nobody approved" in str(result[0])
