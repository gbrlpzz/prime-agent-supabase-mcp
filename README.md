# supabase-mcp

**Official [Supabase](https://supabase.com) MCP integration for Prime Agent.** The
agent talks to Supabase's own MCP server — the same one used by Cursor, Claude,
Windsurf, and other AI assistants — so managing projects, querying databases,
and inspecting schema works out of the box, no self-hosted proxy, no bridge, no
API keys in config.

```
┌──────────────────────────────┐        ┌──────────────────────────────┐
│  Prime Agent kernel          │        │  Supabase (official, remote) │
│  ┌────────────────────────┐  │  OAuth │  ┌──────────────────────────┐ │
│  │ from supabase import   │  │ 2.1    │  │ mcp.supabase.com/mcp    │ │
│  │   supabase             │  │ PKCE + │  │ projects · SQL · tables │ │
│  │ await supabase.execute_│──┼───────▶│  │ migrations · auth       │ │
│  │   sql(...)             │  │  dyn.  │  │ storage · edge functions│ │
│  └────────────────────────┘  │  reg.  │  │ secrets · branches      │ │
│  auth.json: mcp:supabase     │        │  └──────────────────────────┘ │
└──────────────────────────────┘        └──────────────────────────────┘
```

## Why the official server

- **Supabase-reviewed tools** — projects & organizations, `execute_sql` against
  any of your projects, tables/schema introspection, migrations, RLS policies,
  auth users, storage buckets & objects, edge functions, secrets, database
  branches, analytics, and documentation search.
- **Real OAuth, no tokens in your repo** — a one-time browser approval issues
  a scoped token stored only in Prime Agent's `auth.json`, refreshed
  automatically. Nothing is committed, exported, or pasted into config.
- **Fully managed** — remote, streamable-HTTP MCP. Nothing to host, update, or
  keep running.

## Install

Requires [Prime Agent](https://github.com/gbrlpzz/prime-agent-setup) with its
Python kernel (bundled `rlm` runtime).

```bash
# 1. clone and link the skill into place
git clone https://github.com/gbrlpzz/prime-agent-supabase-mcp.git ~/prime-agent-supabase-mcp
rm -rf ~/.agents/skills/supabase
ln -s ~/prime-agent-supabase-mcp ~/.agents/skills/supabase

# 2. make the runtime aware (installs the skill + mcp SDK into the kernel venv)
uv pip install --python ~/.prime/agent/kernel-venv/bin/python -e ~/prime-agent-supabase-mcp
uv pip install --python ~/.prime/agent/kernel-venv/bin/python mcp

# 3. tell Prime Agent about the server (one-time settings entry) and reload
#    mcpServers: { "supabase": { "type": "http", "url": "https://mcp.supabase.com/mcp", "oauth": true } }
#    then run: /reload

# 4. authorize (one-time, opens your browser)
#    /mcp login supabase
```

For Prime Agent instances that already include this skill, steps 1–3 are done;
just run `/mcp login supabase`.

## Usage

From the agent kernel (or any Python session with `rlm` available):

```python
from supabase import supabase, auth_status

auth_status()                        # {'enabled': True, 'expires_fresh': True, ...}
tools = await supabase.list_tools()  # full official tool inventory

# explicit call
out = await supabase.call_tool("execute_sql", {"project_id": "<ref>", "sql": "select 1"})

# auto-bound call (names/args come from the live inventory)
out = await supabase.execute_sql(project_id="<ref>", sql="select 1")
```

Typical flow: `list_organizations` → `list_projects` → pick a `project_id`
(project ref) → `execute_sql` / `list_tables` / `describe_table` /
`list_migrations` / `list_auth_users` / `list_storage_buckets` /
`list_edge_functions` / `list_secrets` / `list_branches`.

### Tool families (Beta)

| Family | Tools |
|---|---|
| **Projects** | `list_projects`, `get_project`, `list_organizations`, `get_project_url`, ... |
| **Database** | `execute_sql`, `list_tables`, `describe_table`, `list_migrations`, `create_migration`, ... |
| **Auth** | `list_auth_users`, `get_auth_user`, ... |
| **Storage** | `list_storage_buckets`, `list_storage_objects`, `upload_storage_object`, ... |
| **Edge Functions** | `list_edge_functions`, `deploy_edge_function`, ... |
| **Secrets** | `list_secrets`, `create_secret`, ... |
| **Branches** | `list_branches`, `create_branch`, `merge_branch`, ... |
| **Analytics** | `get_project_analytics`, ... |
| **Docs** | `search_docs` |

Run `await supabase.list_tools()` for live schemas (names above are indicative;
the exact inventory is fetched from the server).

## Authentication & token lifecycle

- The server implements the latest **MCP Authorization + Streamable HTTP**
  specs. Prime Agent's generic OAuth 2.1 client (PKCE **S256** + **dynamic
  client registration**, RFC 7591) performs the login: it registers a local
  client, opens your browser, and exchanges the code for a token. Supabase's
  authorization server is `https://api.supabase.com` (registration endpoint
  `https://api.supabase.com/platform/oauth/apps/register`).
- The credential lives in `~/.prime/agent/auth.json` under `mcp:supabase` as
  `{type, access, refresh, expires, tokenEndpoint, clientId}` (0600).
- **Refresh** is automatic via the host (`mcp.refresh`). If the host provider
  was never registered, call the module-level `refresh()` (synchronous; wrap in
  `asyncio.to_thread` from the kernel) as a manual fallback.
- Disconnect with `/mcp logout supabase`; re-authorize anytime with
  `/mcp login supabase`.

## Development

```bash
python3 tests/test_skill.py        # standalone tests (no runtime needed for repo checks)
~/.prime/agent/kernel-venv/bin/python -m pytest tests/   # full suite incl. runtime-dependent tests
```

CI (`.github/workflows/ci.yml`) runs the standalone suite on every push.

## Security

- No credentials are stored in this repository or committed to git. The token
  is generated per-login and kept only in Prime Agent's private `auth.json`.
- The integration connects only to `https://mcp.supabase.com/mcp` and
  Supabase's OAuth endpoints (`api.supabase.com`).
- Prefer **read-only** operations (`execute_sql` with `SELECT`) unless the user
  explicitly asks for a mutation; destructive SQL (DROP/TRUNCATE) is never run
  without explicit confirmation.

## License

MIT — see [LICENSE](LICENSE). Supabase is a trademark of Supabase, Inc.; this is
an independent integration (see [NOTICE](NOTICE)).
