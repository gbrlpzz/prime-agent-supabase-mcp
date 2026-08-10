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

from rlm.mcp_base import McpIntegration

__all__ = ["SupabaseMcp", "supabase", "SUPABASE_MCP_URL", "auth_status", "refresh"]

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
            }
        ).encode()
        req = urllib.request.Request(
            cred.get("tokenEndpoint", SUPABASE_TOKEN_ENDPOINT),
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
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
