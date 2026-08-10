---
name: supabase
description: Official Supabase MCP integration for Prime Agent. Manages Supabase projects, databases (SQL, tables, migrations), auth users, storage buckets, edge functions, secrets, branches, and searches Supabase documentation — via Supabase's own MCP server (https://mcp.supabase.com, Beta) with OAuth. Use when the user asks to query or manage Supabase projects, run SQL, inspect schemas/tables, manage branches/migrations/storage/auth/edge functions/secrets, or asks about Supabase platform behavior.
---

# Supabase (official MCP)

Connects the agent to **Supabase's official MCP server** (`https://mcp.supabase.com/mcp`),
the same one used by Cursor, Claude, Windsurf, and other AI assistants. Remote,
streamable-HTTP MCP with OAuth 2.1 (PKCE + dynamic client registration) handled
by the Prime Agent host.

## Authentication (one-time)

1. Make sure `settings.json` has the server entry (installed by default):
   ```json
   "mcpServers": { "supabase": { "type": "http", "url": "https://mcp.supabase.com/mcp", "oauth": true } }
   ```
2. Run `/mcp login supabase` in Prime Agent and approve in the browser
   (Supabase account). The token is stored in the host's `auth.json` under
   `mcp:supabase` and auto-refreshes when it expires.
3. Verify with `/mcp list` (should show `supabase` enabled).
4. `/mcp logout supabase` disconnects.

## Usage (from the agent kernel)

```python
from supabase import supabase, auth_status

auth_status()                              # {'enabled': True, 'expires_fresh': True, ...}
tools = await supabase.list_tools()        # full official tool inventory
out   = await supabase.call_tool("execute_sql", {"project_id": "<ref>", "sql": "select 1"})
# auto-bound call (exact name/args from the inventory):
out   = await supabase.execute_sql(project_id="<ref>", sql="select 1")
```

Tool families (Beta, exact set discoverable via `list_tools()`):

- **Projects**: list/get organizations and projects, project URLs and settings.
- **Database**: run SQL (`execute_sql`), list/describe tables, migrations,
  foreign keys, indexes, RLS policies.
- **Auth**: list users, manage users and identities.
- **Storage**: list buckets and objects, upload/download/list files.
- **Edge Functions**: list/deploy/inspect functions.
- **Secrets**: list/manage project secrets.
- **Branches**: list/create/merge database branches (preview environments).
- **Analytics**: query usage/analytics endpoints.
- **Docs**: search Supabase documentation.

Run `await supabase.list_tools()` for live schemas.

Notes:

- Every call opens a fresh MCP session (the runtime's `McpIntegration` design);
  latency is a bit higher but state never goes stale.
- The official server is in Beta. The OAuth flow registers a local client
  (RFC 7591 dynamic registration) and opens your browser once; the token lives
  only in Prime Agent's `auth.json`.
- For *local development* the Supabase CLI exposes a limited MCP server at
  `http://localhost:54321/mcp` (no OAuth) — the hosted server above is the
  default and covers the full tool set.
