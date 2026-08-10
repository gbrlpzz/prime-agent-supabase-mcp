"""Official Supabase MCP integration for Prime Agent.

Connects to Supabase's official MCP server (https://mcp.supabase.com/mcp, Beta)
using OAuth 2.1 (PKCE + dynamic client registration) managed by the Prime Agent
host.

Authentication (one-time): run `/mcp login supabase` in Prime Agent and approve
in the browser (Supabase account). The token is stored in the host's auth.json
(`mcp:supabase`) and refreshed automatically (host `mcp.refresh`), with
`refresh()` here as a manual fallback.

Usage (from the agent kernel):
    from supabase import supabase, auth_status, refresh

    auth_status()                      # {'enabled': True, 'expires_fresh': True, ...}
    tools = await supabase.list_tools()  # official tool inventory
    out   = await supabase.call_tool("execute_sql", {"project_id": "...", "sql": "select 1"})
    out   = await supabase.execute_sql(project_id="...", sql="select 1")
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from rlm.mcp_base import McpIntegration
except ImportError:  # pragma: no cover - non-Prime-Agent environments (CI)
    McpIntegration = object  # type: ignore[assignment]

__all__ = ["SupabaseMcp", "supabase", "SUPABASE_MCP_URL", "auth_status", "refresh", "login"]

#: Official Supabase MCP endpoint (streamable HTTP + OAuth). Beta.
SUPABASE_MCP_URL = "https://mcp.supabase.com/mcp"

#: Default OAuth token endpoint (used by the manual refresh fallback).
SUPABASE_TOKEN_ENDPOINT = "https://api.supabase.com/v1/oauth/token"


class SupabaseMcp(McpIntegration):
    """Supabase's official MCP server: projects, database SQL, tables,
    migrations, auth users, storage, edge functions, secrets, branches,
    analytics, and docs search.

    ``server``/``url`` match the host's mcpServers entry so credentials in
    auth.json (`mcp:supabase`) and the host's `mcp.config`/`mcp.refresh` line up.
    """

    server = "supabase"
    url = SUPABASE_MCP_URL


#: Module-level singleton the agent imports and awaits tools on.
supabase = SupabaseMcp()


def _agent_dir() -> Path:
    """Resolve the Prime Agent config dir the same way the runtime does."""
    raw = (
        os.environ.get("PRIME_AGENT_CODING_AGENT_DIR")
        or os.environ.get("PI_CODING_AGENT_DIR")
        or str(Path.home() / ".prime" / "agent")
    )
    return Path(raw).expanduser().resolve()


def auth_status() -> dict:
    """Read-only status of the stored ``mcp:supabase`` credential (no secrets)."""
    try:
        cred = json.loads((_agent_dir() / "auth.json").read_text()).get("mcp:supabase")
    except (OSError, ValueError):
        return {"enabled": False, "reason": "auth.json unreadable"}
    if not isinstance(cred, dict) or not cred.get("access"):
        return {
            "enabled": False,
            "reason": "no mcp:supabase credentials - run /mcp login supabase",
        }
    expires = cred.get("expires")
    fresh = isinstance(expires, (int, float)) and time.time() * 1000 < expires
    return {
        "enabled": True,
        "expires_fresh": fresh,
        "type": cred.get("type", "oauth"),
    }




# ---------------------------------------------------------------------------
# Interactive OAuth login (PKCE S256 + dynamic client registration, RFC 7591)
#
# The host's /mcp login flow discovers OAuth metadata via well-known URLs at
# the server origin; Supabase's MCP server only exposes its metadata through
# the RFC 9728 `resource_metadata` link in the 401 WWW-Authenticate header.
# This module-level login() implements the full flow directly so the
# integration works on any host, patched or not.
# ---------------------------------------------------------------------------

import base64
import hashlib
import http.server
import re
import secrets
import subprocess
import sys
import threading
import urllib.parse
import urllib.error
import urllib.request
import webbrowser

#: Localhost callback ports for the OAuth redirect (matches the host's range).
LOGIN_PORT_START = 53700
LOGIN_PORT_COUNT = 10

_UA = "prime-agent-supabase-mcp/0.1"


def _http_get(url: str, accept: str = "application/json") -> tuple[int, dict, str]:
    """GET and return (status, headers, body)."""
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, dict(resp.headers), resp.read().decode()


def _parse_resource_metadata(header: str | None) -> str | None:
    """Extract the RFC 9728 resource_metadata URL from a WWW-Authenticate header."""
    if not header:
        return None
    m = re.search(r'resource_metadata\s*=\s*"([^"]+)"', header, re.IGNORECASE)
    return m.group(1) if m else None


def _discover_metadata() -> dict:
    """Discover Supabase MCP OAuth metadata via the 401 WWW-Authenticate link."""
    status, headers, body = 401, {}, ""
    try:
        status, headers, body = _http_get(
            SUPABASE_MCP_URL, accept="application/json, text/event-stream"
        )
    except urllib.error.HTTPError as exc:
        status = exc.code
        headers = dict(exc.headers or {})
        body = exc.read().decode(errors="replace")
    # RFC 9728: the 401 WWW-Authenticate header links to protected-resource
    # metadata, which in turn names the authorization server(s).
    meta_url = None
    if status == 401:
        meta_url = _parse_resource_metadata(headers.get("WWW-Authenticate"))
    if not meta_url:
        # Fallback: the standard well-known location under the MCP path.
        meta_url = "https://mcp.supabase.com/.well-known/oauth-protected-resource/mcp"
    _, _, body = _http_get(meta_url)
    pr_meta = json.loads(body)

    # Full AS metadata: prefer the explicit authorization_servers entry, else
    # the same origin's well-known document.
    as_origin = None
    servers = pr_meta.get("authorization_servers") or []
    if servers:
        as_origin = str(servers[0]).rstrip("/")
    elif meta_url.startswith("https://"):
        as_origin = urllib.parse.urlsplit(meta_url).netloc and f"https://{urllib.parse.urlsplit(meta_url).netloc}"
    if not as_origin:
        raise RuntimeError(f"no authorization server in protected-resource metadata {meta_url}")
    _, _, as_body = _http_get(f"{as_origin}/.well-known/oauth-authorization-server")
    meta = json.loads(as_body)
    for key in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if not meta.get(key):
            raise RuntimeError(f"OAuth metadata from {as_origin} lacks {key}")
    if not meta.get("scopes_supported"):
        meta["scopes_supported"] = pr_meta.get("scopes_supported") or []
    return meta


def _register_client(meta: dict) -> tuple[str, str | None]:
    """Dynamic client registration (RFC 7591). Returns (client_id, client_secret|None)."""
    redirect_uris = [
        f"http://localhost:{LOGIN_PORT_START + i}/callback"
        for i in range(LOGIN_PORT_COUNT)
    ]
    body = json.dumps(
        {
            "client_name": "Prime Agent (supabase)",
            "redirect_uris": redirect_uris,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }
    ).encode()
    req = urllib.request.Request(
        meta["registration_endpoint"],
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": _UA},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode())
    if not data.get("client_id"):
        raise RuntimeError(f"Registration at {meta['registration_endpoint']} returned no client_id")
    return data["client_id"], data.get("client_secret")


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _pkce_pair() -> tuple[str, str]:
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    code = None
    state = None
    ready = threading.Event()

    def log_message(self, *args):  # silence
        pass

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        qs = urllib.parse.parse_qs(parsed.query)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(
            b"<html><body><h2>Prime Agent + Supabase</h2><p>Login complete. "
            b"You can close this window.</p></body></html>"
        )
        _CallbackHandler.code = qs.get("code", [None])[0]
        _CallbackHandler.state = qs.get("state", [None])[0]
        _CallbackHandler.ready.set()


def _start_callback_server():
    for port in range(LOGIN_PORT_START, LOGIN_PORT_START + LOGIN_PORT_COUNT):
        try:
            server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
            return server, f"http://localhost:{port}/callback"
        except OSError:
            continue
    raise RuntimeError("no free callback port in 53700-53709")


def _open_browser(url: str) -> None:
    """Open the authorization URL in the default browser (macOS fallback)."""
    try:
        if webbrowser.open(url):
            return
    except Exception:
        pass
    if sys.platform == "darwin":
        subprocess.Popen(["open", url])
    else:
        subprocess.Popen(["xdg-open", url])


def login(timeout: int = 180) -> bool:
    """Interactive OAuth login: opens the browser, stores credentials in auth.json.

    Call from the kernel with ``await asyncio.to_thread(login)``. On success
    writes ``mcp:supabase`` into the host's auth.json (0600) and returns True.
    """
    _CallbackHandler.code = None
    _CallbackHandler.state = None
    _CallbackHandler.ready.clear()

    meta = _discover_metadata()
    client_id, client_secret = _register_client(meta)
    verifier, challenge = _pkce_pair()
    state = _b64url(secrets.token_bytes(24))

    server, redirect_uri = _start_callback_server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        params = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
                "scope": " ".join(meta.get("scopes_supported") or []),
            }
        )
        auth_url = f"{meta['authorization_endpoint']}?{params}"
        print(f"Open this URL to authorize: {auth_url}")
        _open_browser(auth_url)

        if not _CallbackHandler.ready.wait(timeout):
            raise RuntimeError("timed out waiting for the browser redirect")
        if _CallbackHandler.state != state:
            raise RuntimeError("OAuth state mismatch")
        code = _CallbackHandler.code
        if not code:
            raise RuntimeError("no authorization code received")

        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        }
        if not client_secret:
            raise RuntimeError(
                "registration returned no client_secret (api.supabase.com requires it)"
            )
        data = urllib.parse.urlencode({**form, "client_secret": client_secret}).encode()
        req = urllib.request.Request(
            meta["token_endpoint"],
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": _UA},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            tok = json.loads(resp.read().decode())

        expires = int(time.time() * 1000) + int(tok.get("expires_in", 3600)) * 1000 - 5 * 60 * 1000
        cred = {
            "type": "oauth",
            "access": tok["access_token"],
            "refresh": tok.get("refresh_token", ""),
            "expires": expires,
            "tokenEndpoint": meta["token_endpoint"],
            "clientId": client_id,
        }
        if client_secret:
            cred["clientSecret"] = client_secret

        auth_path = _agent_dir() / "auth.json"
        auth = json.loads(auth_path.read_text()) if auth_path.exists() else {}
        auth["mcp:supabase"] = cred
        auth_path.write_text(json.dumps(auth, indent=2))
        os.chmod(auth_path, 0o600)
        return True
    finally:
        server.shutdown()
        server.server_close()


def refresh() -> bool:
    """Manually refresh the stored OAuth token (synchronous, safe to call from
    the kernel via ``await asyncio.to_thread(refresh)``).

    Fallback for when the host's automatic ``mcp.refresh`` is unavailable (the
    host provider was never registered). Rewrites ``auth.json`` in place; the
    kernel re-reads it on the next tool call.
    """
    try:
        auth_path = _agent_dir() / "auth.json"
        auth = json.loads(auth_path.read_text())
        cred = auth.get("mcp:supabase")
        if not isinstance(cred, dict) or not cred.get("refresh"):
            return False
        data = urllib.parse.urlencode(
            {
                "grant_type": "refresh_token",
                "refresh_token": cred["refresh"],
                "client_id": cred.get("clientId", ""),
                **({"client_secret": cred["clientSecret"]} if cred.get("clientSecret") else {}),
            }
        ).encode()
        req = urllib.request.Request(
            cred.get("tokenEndpoint", SUPABASE_TOKEN_ENDPOINT),
            data=data,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                # api.supabase.com sits behind Cloudflare: a bare urllib UA gets
                # HTTP 403 (error 1010). Same UA as the login exchange.
                "User-Agent": _UA,
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            tok = json.loads(resp.read().decode())
        cred["access"] = tok.get("access_token", cred.get("access"))
        cred["refresh"] = tok.get("refresh_token") or cred.get("refresh", "")
        cred["expires"] = (
            int(time.time() * 1000)
            + int(tok.get("expires_in", 3600)) * 1000
            - 5 * 60 * 1000
        )
        auth["mcp:supabase"] = cred
        auth_path.write_text(json.dumps(auth, indent=2))
        return True
    except Exception:
        return False
