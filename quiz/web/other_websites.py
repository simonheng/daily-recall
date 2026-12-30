"""Refuses changes that another website asks for.

The app has no login, so whoever can send it a form can change it. A harmful website, open in a browser at
home, can send one to the app's address, for example to delete a topic. The browser says where a request comes
from, and a website can't change what it says.

Only requests that can change something are checked. Reading must work from anywhere, because another site,
such as a Home Assistant dashboard, may show the app in an iframe.
"""

from urllib.parse import SplitResult, urlsplit

from fastapi import Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

from quiz.web.helpers import templates

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Sec-Fetch-Site of a request from the app's own page, or one the user made in the browser itself.
OWN_FETCH_SITES = {"same-origin", "none"}
DEFAULT_PORTS = {"http": 80, "https": 443}


class RefuseOtherWebsites:
    """ASGI middleware. It only looks at the headers, so nothing of a refused upload is read."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            request = Request(scope)
            if not is_allowed(request):
                # In a thread, because the page reads the colour scheme from the database.
                refusal = await run_in_threadpool(refusal_page, request)
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


def is_allowed(request: Request) -> bool:
    if request.method in SAFE_METHODS:
        return True
    fetch_site = request.headers.get("Sec-Fetch-Site")
    if fetch_site is not None:
        return fetch_site in OWN_FETCH_SITES
    # Browsers leave Sec-Fetch-Site out on plain http, except on localhost. They do send Origin.
    origin = request.headers.get("Origin")
    if origin is None:
        # Not a browser, such as curl or a script: every current browser sends Origin with a POST.
        return True
    return is_same_address(origin, request.headers.get("Host", ""))


def is_same_address(origin: str, host: str) -> bool:
    """Do the Origin and the Host header name the same host and port?

    The scheme is not compared: a proxy that ends https passes the request on as http.
    """
    try:
        origin_url = urlsplit(origin)
        default_port = DEFAULT_PORTS.get(origin_url.scheme)
        origin_address = address_of(origin_url, default_port)
        host_address = address_of(urlsplit(f"//{host}"), default_port)
    except ValueError:
        return False
    # "null", which a browser sends when it won't say where a request comes from, has no host name.
    host_name, _port = origin_address
    return host_name is not None and origin_address == host_address


def address_of(url: SplitResult, default_port: int | None) -> tuple[str | None, int | None]:
    """The host name in small letters, and the port, which is None when it is the default one."""
    port = None if url.port == default_port else url.port
    return url.hostname, port


def refusal_page(request: Request) -> Response:
    return templates.TemplateResponse(request, "refused.html", status_code=403)
