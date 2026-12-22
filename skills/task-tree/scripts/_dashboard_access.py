"""Which requests may open files, write comments or start builds."""

from __future__ import annotations

import ipaddress
import os
import socket

from fastapi import HTTPException, Request

import _dashboard_state


def _is_loopback_host(host: str) -> bool:
    """True when *host* names the local machine only."""
    h = (host or "").strip().strip("[]")
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _authority_host(authority: str) -> str:
    """The host of a ``Host`` header, without its port or an IPv6 literal's brackets."""
    host = (authority or "").strip()
    if host.startswith("["):
        host = host.partition("]")[0].lstrip("[")
    elif host.count(":") == 1:
        host = host.rpartition(":")[0]
    return host


def _same_origin_headers(request: Request, trusted_authority) -> None:
    """Refuse a request whose headers do not show a same-origin browser.

    *trusted_authority* on the ``Host`` header closes DNS rebinding, which makes
    an attacker page genuinely same-origin; the ``Sec-Fetch-Site`` check refuses
    what a browser marks as coming from another site or an opaque-origin
    (sandboxed) page.  Enough alone for a method a browser preflights
    cross-origin, such as PATCH or DELETE.
    """
    if not request.scope.get("superra.remote") and not trusted_authority(request.headers.get("host", "")):
        raise HTTPException(status_code=403, detail="Untrusted Host header")
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in ("same-origin", "none"):
        raise HTTPException(status_code=403, detail="Cross-site request refused")


async def _same_origin_json(request: Request, trusted_authority) -> dict:
    """The JSON object body of a same-origin request, or the refusal.

    Requiring ``application/json`` forces a preflight on any cross-origin
    ``fetch``, which fails because no CORS middleware is installed; the header
    checks (``_same_origin_headers``) close the simple-form-POST path that skips
    the preflight and DNS rebinding.
    """
    _same_origin_headers(request, trusted_authority)
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(status_code=415, detail="Expected application/json")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Malformed JSON body")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    return body


def _is_local_viewer(request: Request) -> bool:
    """True when the browser runs on this server's machine, so a file opened here
    lands in front of the person who clicked. Never in doc mode.

    Decided per request, since one bind can serve a phone and this desktop at once.
    The peer must be loopback or the address the connection arrived on, which a
    remote peer cannot forge over TCP, and ``Host`` must name one of those, which
    neither a rebinding page nor a reverse proxy does.
    """
    if _dashboard_state.DOC_MODE or request.scope.get("superra.remote") or request.client is None:
        return False
    return (_names_this_machine(request, request.client.host)
            and _names_this_machine(request, _authority_host(request.headers.get("host", ""))))


def _names_this_machine(request: Request, host: str) -> bool:
    """True when *host* is loopback or the address this connection arrived on.
    A dual-stack bind reports an IPv4 peer as ``::ffff:a.b.c.d``; both sides
    compare unmapped."""
    def unmapped(h: str) -> str:
        try:
            ip = ipaddress.ip_address(h)
        except ValueError:
            return h
        return str(getattr(ip, "ipv4_mapped", None) or ip)

    host = unmapped(host)
    return _is_loopback_host(host) or host == unmapped((request.scope.get("server") or ("",))[0])


BUILD_HOSTS_ENV_VAR = "SUPERRA_DASHBOARD_HOSTS"


def _machine_names() -> set[str]:
    """This machine's own names, the ``--host`` it serves on, and any the operator
    lists in ``SUPERRA_DASHBOARD_HOSTS``."""
    names = {socket.gethostname(), socket.getfqdn()}
    names |= {n.split(".")[0] for n in list(names)}
    names |= {n + ".local" for n in list(names) if "." not in n}
    names |= set(os.environ.get(BUILD_HOSTS_ENV_VAR, "").split(","))
    names.add(_dashboard_state.SERVE_HOST)  # the --host name the startup URL prints
    return {n.strip().lower().rstrip(".") for n in names if n.strip()}


def _is_trusted_authority(authority: str) -> bool:
    """True when a ``Host`` header names this machine: loopback, an IP literal, or
    one of its own names.  A rebinding page sends its own domain, which is none of
    these, and an IP literal involves no DNS to rebind."""
    host = _authority_host(authority).lower().rstrip(".")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return host == "localhost" or host in _machine_names()
