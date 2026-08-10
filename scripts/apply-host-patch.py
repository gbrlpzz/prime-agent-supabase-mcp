#!/usr/bin/env python3
"""Apply the Prime Agent host OAuth patch needed for Supabase MCP.

The bundled @earendil-works/pi-ai OAuth client (prime-agent host) discovers
server metadata only via well-known URLs and never sends client_secret on
token exchanges. Supabase's MCP server needs both:

  1. RFC 9728 resource_metadata discovery (401 WWW-Authenticate link), and
  2. the registered client_secret on every token exchange (else HTTP 422).

This script patches dist/mcp/oauth.js in place. It is idempotent (safe to run
repeatedly) and backs up the pristine file to
oauth.js.orig-before-supabase-patch on first run. Re-run after any
`npm update -g prime-agent` or reinstall of prime-agent.

Usage:
    python3 scripts/apply-host-patch.py [path-to-oauth.js]
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPLACEMENTS = [
    (
        '    throw new Error(`Could not discover OAuth metadata for ${origin}. ` +\n        `Tried ${candidates.join(", ")}. Last error: ${String(lastError)}`);',
        '    // RFC 9728 fallback: some servers (e.g. mcp.supabase.com) expose metadata only\n    // through the resource_metadata link in the 401 WWW-Authenticate header.\n    try {\n        const res = await fetch(url, { headers: { Accept: "application/json, text/event-stream" } });\n        const auth = res.headers.get("www-authenticate") || "";\n        const m = auth.match(/resource_metadata\\s*=\\s*"([^"]+)"/i);\n        if (m) {\n            const pr = await (await fetch(m[1])).json();\n            const as = (pr.authorization_servers || [])[0];\n            if (as) {\n                const meta = await fetchJson(`${String(as).replace(/\\/$/, "")}/.well-known/oauth-authorization-server`);\n                if (meta.authorization_endpoint && meta.token_endpoint) {\n                    return meta;\n                }\n            }\n        }\n        lastError = new Error(`no resource_metadata link in WWW-Authenticate (${auth || "none"})`);\n    }\n    catch (error) {\n        lastError = error;\n    }\n    throw new Error(`Could not discover OAuth metadata for ${origin}. ` +\n        `Tried ${candidates.join(", ")} plus RFC 9728 resource metadata. Last error: ${String(lastError)}`);',
    ),
    (
        '    return data.client_id;\n}',
        '    return { clientId: data.client_id, clientSecret: data.client_secret };\n}',
    ),
    (
        '        let clientId = config.clientId;\n        if (!clientId) {',
        '        let clientId = config.clientId;\n        let clientSecret;\n        if (!clientId) {',
    ),
    (
        '            callbacks.onProgress?.("Registering OAuth client…");\n            clientId = await registerClient(meta.registration_endpoint, `Prime Agent (${label})`);',
        '            callbacks.onProgress?.("Registering OAuth client…");\n            const reg = await registerClient(meta.registration_endpoint, `Prime Agent (${label})`);\n            clientId = reg.clientId;\n            clientSecret = reg.clientSecret;',
    ),
    (
        '                client_id: clientId,\n                code_verifier: verifier,\n            });\n            return toCredentials(token, meta.token_endpoint, clientId);',
        '                client_id: clientId,\n                code_verifier: verifier,\n                ...(clientSecret ? { client_secret: clientSecret } : {}),\n            });\n            return toCredentials(token, meta.token_endpoint, clientId, undefined, clientSecret);',
    ),
    (
        'function toCredentials(token, tokenEndpoint, clientId, previousRefresh) {',
        'function toCredentials(token, tokenEndpoint, clientId, previousRefresh, clientSecret) {',
    ),
    (
        '        tokenEndpoint,\n        clientId,\n    };\n}',
        '        tokenEndpoint,\n        clientId,\n        ...(clientSecret ? { clientSecret } : {}),\n    };\n}',
    ),
    (
        '        const clientId = creds.clientId ?? config.clientId;\n        if (!creds.refresh) {',
        '        const clientId = creds.clientId ?? config.clientId;\n        const clientSecret = creds.clientSecret;\n        if (!creds.refresh) {',
    ),
    (
        '            refresh_token: creds.refresh,\n            ...(clientId ? { client_id: clientId } : {}),\n        });\n        return toCredentials(token, tokenEndpoint, clientId ?? "", creds.refresh);',
        '            refresh_token: creds.refresh,\n            ...(clientId ? { client_id: clientId } : {}),\n            ...(clientSecret ? { client_secret: clientSecret } : {}),\n        });\n        return toCredentials(token, tokenEndpoint, clientId ?? "", creds.refresh, clientSecret);',
    ),
]


def find_oauth_js() -> Path | None:
    """Locate the bundled oauth.js under the global prime-agent install."""
    roots = []
    npm_root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
    if npm_root:
        roots.append(Path(npm_root))
    roots.append(Path("/opt/homebrew/lib/node_modules"))
    for root in roots:
        cand = root / "prime-agent" / "node_modules" / "@earendil-works" / "pi-ai" / "dist" / "mcp" / "oauth.js"
        if cand.exists():
            return cand
    return None


def main(argv: list[str]) -> int:
    target = Path(argv[0]) if argv else find_oauth_js()
    if target is None:
        print("oauth.js not found - pass the path explicitly", file=sys.stderr)
        return 1
    backup = target.with_name(target.name + ".orig-before-supabase-patch")
    original = target.read_text()

    if not backup.exists():
        backup.write_text(original)
        print(f"backup written: {backup}")

    content = original
    applied = 0
    for old, new in REPLACEMENTS:
        if new in content:
            continue  # already applied
        if old not in content:
            print(f"SKIP (pattern not found, maybe version drift): {old[:60]!r}...", file=sys.stderr)
            continue
        content = content.replace(old, new)
        applied += 1

    if applied == 0:
        print(f"{target}: already fully patched (nothing to do)")
        return 0

    target.write_text(content)
    print(f"{target}: applied {applied} patch(es)")
    if shutil.which("node"):
        check = subprocess.run(["node", "--check", str(target)], capture_output=True, text=True)
        if check.returncode != 0:
            print("node --check FAILED - restoring backup", file=sys.stderr)
            target.write_text(original)
            print(check.stderr, file=sys.stderr)
            return 1
        print("node --check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
