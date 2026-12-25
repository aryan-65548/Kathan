"""The family passcode: a login page, a signed session cookie, and a gate.

The gate stands in front of the whole app, so a new page or route is protected
without having to remember it.
"""

import hashlib
import hmac
import html
import threading
import time
from collections.abc import Callable
from urllib.parse import quote

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from app.config import Settings

COOKIE_NAME = "kathan_session"
SESSION_SECONDS = 30 * 24 * 60 * 60

# Everything else needs the session cookie.
OPEN_PATHS = {"/api/health", "/api/login", "/login"}

MIN_PASSCODE_LENGTH = 8
MIN_SECRET_LENGTH = 32

# Wrong passcodes allowed in this time, from one address and from everyone.
GUESS_SECONDS = 10 * 60
MAX_GUESSES = 10
MAX_GUESSES_TOTAL = 100


def setup_problem(settings: Settings) -> str | None:
    """Return what is missing, or None. Without a passcode, nobody can enter."""
    if len(settings.app_passcode) < MIN_PASSCODE_LENGTH:
        return f"Set APP_PASSCODE in .env, with at least {MIN_PASSCODE_LENGTH} characters."
    if len(settings.session_secret) < MIN_SECRET_LENGTH:
        return f"Set SESSION_SECRET in .env, with at least {MIN_SECRET_LENGTH} characters."
    return None


def passcode_matches(settings: Settings, passcode: str) -> bool:
    return hmac.compare_digest(passcode.encode("utf-8"), settings.app_passcode.encode("utf-8"))


def make_session(settings: Settings) -> str:
    """Return a cookie value that nobody can make without the session secret."""
    expires = str(int(time.time()) + SESSION_SECONDS)
    return f"{expires}.{_sign(settings, expires)}"


def is_signed_in(settings: Settings, cookie: str) -> bool:
    if setup_problem(settings):
        return False
    expires, _, signature = cookie.partition(".")
    good = hmac.compare_digest(signature.encode("utf-8"), _sign(settings, expires).encode())
    return good and int(expires) > time.time()


def _sign(settings: Settings, expires: str) -> str:
    # The passcode is part of it, so changing the passcode signs everyone out.
    message = f"{expires}\n{settings.app_passcode}".encode("utf-8")
    return hmac.new(settings.session_secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


class GuessLimit:
    """Counts login attempts, so the passcode cannot be found by trying them all."""

    def __init__(self):
        self._lock = threading.Lock()
        self._times: dict[str, list[float]] = {}

    def allow(self, address: str) -> bool:
        """Count one attempt, unless there have been too many already."""
        oldest = time.monotonic() - GUESS_SECONDS
        with self._lock:
            self._times = {
                known: recent
                for known, times in self._times.items()
                if (recent := [moment for moment in times if moment > oldest])
            }
            mine = self._times.get(address, [])
            total = sum(len(times) for times in self._times.values())
            if len(mine) >= MAX_GUESSES or total >= MAX_GUESSES_TOTAL:
                return False
            self._times[address] = [*mine, time.monotonic()]
            return True

    def forget(self, address: str) -> None:
        """A correct passcode clears earlier mistakes."""
        with self._lock:
            self._times.pop(address, None)


class Gate:
    """Lets a request through only with a valid session cookie."""

    def __init__(self, app, get_settings: Callable[[], Settings]):
        self.app = app
        self.get_settings = get_settings

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            return  # Kathan has no WebSockets.

        path = scope["path"]

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                # Family pages and words must not stay in a shared browser.
                headers.setdefault("Cache-Control", "no-store")
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "same-origin"
            await send(message)

        app = self.app
        if path not in OPEN_PATHS:
            request = Request(scope)
            cookie = request.cookies.get(COOKIE_NAME, "")
            if not is_signed_in(self.get_settings(), cookie):
                app = _refuse(request)
        await app(scope, receive, send_with_headers)


def _refuse(request: Request):
    path = request.url.path
    if path.startswith("/api/") or request.method not in ("GET", "HEAD"):
        return JSONResponse({"detail": "Please enter the passcode first"}, 401)
    target = f"{path}?{request.url.query}" if request.url.query else path
    return RedirectResponse(f"/login?next={quote(target, safe='')}", 303)


def safe_next(target: str) -> str:
    """Only return to a page of this site, never to another site."""
    bad = not target.startswith("/") or target.startswith("//") or "\\" in target
    if bad or not target.isprintable() or target.startswith(("/login", "/api/")):
        return "/"
    return target


def login_page(target: str, problem: str = "") -> str:
    """A small page of its own, so nothing else of the app is open to strangers."""
    return LOGIN_PAGE.replace("{next}", html.escape(target)).replace(
        "{problem}", html.escape(problem)
    )


LOGIN_PAGE = """\
<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <meta name="robots" content="noindex" />
    <title>Kathan</title>
    <style>
      body { margin: 0; background: #fffbeb; color: #1c1917; font: 1.25rem system-ui, sans-serif; }
      main { max-width: 24rem; margin: 0 auto; padding: 4rem 1.5rem; }
      h1 { font-size: 2.25rem; }
      label { display: block; font-weight: 600; margin-bottom: 0.5rem; }
      input, button { box-sizing: border-box; width: 100%; font: inherit; padding: 0.75rem 1rem; }
      input { border: 2px solid #78716c; border-radius: 0.75rem; background: white; }
      button { margin-top: 1.5rem; border: 0; border-radius: 9999px; background: #166534;
        color: white; font-weight: 700; cursor: pointer; }
      .problem { color: #991b1b; font-weight: 600; }
    </style>
  </head>
  <body>
    <main>
      <h1>Kathan</h1>
      <form method="post" action="/api/login">
        <input type="hidden" name="next" value="{next}" />
        <label for="passcode">Family passcode · <span lang="hi">पासकोड</span></label>
        <input id="passcode" name="passcode" type="password" required autofocus
          autocomplete="current-password" />
        <p class="problem" role="alert">{problem}</p>
        <button type="submit">Enter</button>
      </form>
    </main>
  </body>
</html>
"""
