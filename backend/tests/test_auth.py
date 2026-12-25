"""Tests for the passcode, with a made-up passcode and secret."""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import auth, main
from app.auth import COOKIE_NAME, OPEN_PATHS, is_signed_in, make_session, safe_next
from app.config import Settings

PASSCODE = "नमूना-passcode"


@pytest.fixture
def settings(tmp_path):
    return Settings(app_passcode=PASSCODE, session_secret="s" * 32, data_dir=tmp_path)


@pytest.fixture
def pages(tmp_path):
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("the React app")
    (folder / "assets" / "app.js").write_text("code")
    (folder / "hmm.wav").write_bytes(b"sound")
    (tmp_path / "private.txt").write_text("private")
    return folder


@pytest.fixture
def open_client(monkeypatch, settings, pages):
    """Return a function that makes a visitor who has not signed in."""
    original = main.get_settings
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "guess_limit", auth.GuessLimit())
    monkeypatch.setattr(main, "PAGES_DIR", pages)
    main.app.dependency_overrides[original] = lambda: settings
    main.app.dependency_overrides[main.get_client] = lambda: None

    def visit(base_url="http://testserver", address="1.1.1.1"):
        return TestClient(
            main.app, base_url=base_url, client=(address, 1), follow_redirects=False
        )

    yield visit
    main.app.dependency_overrides.clear()


@pytest.fixture
def client(open_client):
    return open_client()


def login(client, passcode=PASSCODE, next="/"):
    return client.post("/api/login", data={"passcode": passcode, "next": next})


def all_routes():
    for route in main.app.routes:
        for method in getattr(route, "methods", None) or ["GET"]:
            yield method, route.path


def test_every_route_needs_the_passcode(client):
    checked = 0
    for method, path in all_routes():
        if path in OPEN_PATHS:
            continue
        address = path.replace("{path:path}", "archive")
        for name in ("call_id", "story_id", "turn_id"):
            address = address.replace("{%s}" % name, "1")
        response = client.request(method, address)
        page = method in ("GET", "HEAD") and not path.startswith("/api/")
        assert response.status_code == (303 if page else 401), (method, path)
        checked += 1
    assert checked > 12
    assert any(isinstance(route, APIRoute) for route in main.app.routes)


def test_only_these_paths_are_open(client):
    assert OPEN_PATHS == {"/api/health", "/api/login", "/login"}
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/login").status_code == 200


@pytest.mark.parametrize(
    "path",
    ["/", "/archive", "/hmm.wav", "/assets/app.js", "/index.html", "/docs", "/openapi.json",
     "//api/health", "/api/health/", "/login/", "/api/health/../stories"],
)  # fmt: skip
def test_nothing_else_opens_without_the_passcode(client, path):
    response = client.get(f"http://testserver{path}")
    assert response.status_code in (303, 401)
    assert "React" not in response.text


def test_visitor_logs_in_and_returns_to_their_page(client):
    response = client.get("/call/5?a=1&b=2")
    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=%2Fcall%2F5%3Fa%3D1%26b%3D2"
    assert 'value="/call/5?a=1&amp;b=2"' in client.get(response.headers["location"]).text

    response = login(client, next="/call/5?a=1&b=2")
    assert (response.status_code, response.headers["location"]) == (303, "/call/5?a=1&b=2")
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "secure" not in cookie
    assert PASSCODE not in response.headers["set-cookie"]
    assert client.get("/call/5").text == "the React app"
    assert client.get("/api/stories").json() == []


def test_cookie_is_only_sent_over_https_online(open_client):
    client = open_client("https://testserver")
    assert "secure" in login(client).headers["set-cookie"].lower()
    assert client.get("/archive").status_code == 200


@pytest.mark.parametrize("passcode", ["", "wrong", PASSCODE + " ", PASSCODE.upper()])
def test_wrong_passcode_does_not_open_anything(client, passcode):
    response = login(client, passcode)
    assert response.status_code == 401
    assert "not right" in response.text
    assert "set-cookie" not in response.headers
    assert client.get("/api/stories").status_code == 401


def test_too_many_guesses_are_stopped(open_client, monkeypatch):
    guesser, family = open_client(), open_client(address="2.2.2.2")
    for _ in range(auth.MAX_GUESSES):
        assert login(guesser, "wrong").status_code == 401
    # Even the right passcode must wait, or guessing could simply go on.
    assert login(guesser).status_code == 429
    assert login(family).status_code == 303

    later = auth.time.monotonic() + auth.GUESS_SECONDS + 1
    monkeypatch.setattr(auth.time, "monotonic", lambda: later)
    assert login(guesser).status_code == 303


def test_guesses_from_many_addresses_are_stopped(open_client):
    for number in range(auth.MAX_GUESSES_TOTAL):
        assert login(open_client(address=f"3.3.3.{number}"), "wrong").status_code == 401
    assert login(open_client(address="4.4.4.4"), "wrong").status_code == 429


def test_correct_passcode_clears_mistakes(client):
    for _ in range(3):
        for _ in range(auth.MAX_GUESSES - 1):
            login(client, "wrong")
        assert login(client).status_code == 303


def test_changed_or_old_sessions_are_refused(settings, monkeypatch):
    session = make_session(settings)
    expires, signature = session.split(".")
    assert is_signed_in(settings, session)
    for bad in ("", ".", "x", f"{int(expires) + 1}.{signature}", f"{expires}.", f"{expires}.é"):
        assert not is_signed_in(settings, bad)
    for change in ({"app_passcode": "another-passcode"}, {"session_secret": "t" * 32}):
        changed = Settings(**{**vars(settings), **change})
        assert not is_signed_in(changed, session)
    monkeypatch.setattr(auth.time, "time", lambda: int(expires))
    assert not is_signed_in(settings, session)


@pytest.mark.parametrize(
    "change",
    [{"app_passcode": ""}, {"app_passcode": "short"}, {"session_secret": ""},
     {"session_secret": "short"}],
)  # fmt: skip
def test_nobody_enters_until_it_is_set_up(open_client, settings, monkeypatch, change):
    unsafe = Settings(**{**vars(settings), **change})
    client = open_client()
    monkeypatch.setattr(main, "get_settings", lambda: unsafe)
    for original in list(main.app.dependency_overrides):
        if original is not main.get_client:
            main.app.dependency_overrides[original] = lambda: unsafe
    response = login(client, unsafe.app_passcode)
    assert response.status_code == 503
    assert next(iter(change)).upper() in response.text
    client.cookies.set(COOKIE_NAME, make_session(unsafe))
    assert client.get("/api/stories").status_code == 401


@pytest.mark.parametrize(
    ("target", "result"),
    [
        ("/story/3", "/story/3"),
        ("/call/5?a=1", "/call/5?a=1"),
        ("", "/"),
        ("story", "/"),
        ("//evil.example", "/"),
        ("/\\evil.example", "/"),
        ("https://evil.example", "/"),
        ("/\t/evil.example", "/"),
        ("/a\r\nSet-Cookie: x", "/"),
        ("/login?next=/", "/"),
        ("/api/stories", "/"),
    ],
)
def test_login_only_returns_to_this_site(client, target, result):
    assert safe_next(target) == result
    assert login(client, next=target).headers["location"] == result


def test_login_page_cannot_be_filled_with_code(client):
    page = client.get("/login", params={"next": '/"><script>alert(1)</script>'}).text
    assert "<script>" not in page


def test_huge_login_is_refused(client):
    assert login(client, "a" * main.MAX_LOGIN_BYTES).status_code == 413


def test_pages_and_files_after_login(client):
    login(client)
    for path in ("/", "/setup", "/story/3", "/private.txt", "/..%2fprivate.txt"):
        response = client.get(path)
        assert response.text == "the React app", path
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-frame-options"] == "DENY"
    assert client.get("/hmm.wav").content == b"sound"
    asset = client.get("/assets/app.js")
    assert asset.text == "code"
    assert "immutable" in asset.headers["cache-control"]
    for path in ("/assets/old.js", "/api/unknown", "/api"):
        assert client.get(path).status_code == 404


def test_pages_that_are_not_built(client, monkeypatch, tmp_path):
    login(client)
    monkeypatch.setattr(main, "PAGES_DIR", tmp_path / "missing")
    assert client.get("/archive").status_code == 404
