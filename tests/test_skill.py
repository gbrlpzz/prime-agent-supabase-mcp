#!/usr/bin/env python3
"""Standalone tests for the supabase skill.

Repo-level checks run without any Prime Agent runtime. Runtime-dependent
checks (auth/token resolution) are skipped when `rlm` is unavailable, and use
a temp agent dir so nothing touches the real auth.json.
"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

sys.path.insert(0, str(REPO / "src"))
try:
    import supabase as supabase_mod  # noqa: F401
    from supabase import SUPABASE_MCP_URL, SupabaseMcp, auth_status, refresh, supabase

    HAS_RUNTIME = True
except Exception as exc:  # pragma: no cover - depends on local env
    HAS_RUNTIME = False
    _import_error = exc

try:
    import rlm  # noqa: F401

    HAS_RLM = True
except Exception:
    HAS_RLM = False


class RepoStructureTest(unittest.TestCase):
    """Checks that run anywhere (CI, no Prime Agent runtime)."""

    def test_required_files_exist(self):
        for name in (
            "README.md",
            "SKILL.md",
            "LICENSE",
            "NOTICE",
            "package.json",
            "pyproject.toml",
            "index.py",
            "src/supabase/__init__.py",
            "tests/test_skill.py",
        ):
            self.assertTrue((REPO / name).exists(), f"missing {name}")

    def test_license_is_pure_mit(self):
        text = (REPO / "LICENSE").read_text()
        self.assertTrue(text.startswith("MIT License\n\nCopyright (c) 2026"))
        self.assertIn("Permission is hereby granted", text)
        # appended attribution would make GitHub report NOASSERTION
        self.assertLess(len(text.splitlines()), 25)

    def test_package_json_metadata(self):
        pkg = json.loads((REPO / "package.json").read_text())
        self.assertEqual(pkg["python_import"], "supabase")
        self.assertEqual(pkg["callable"], "SupabaseMcp")
        self.assertEqual(pkg["main"], "index.py")

    def test_no_credentials_in_repo(self):
        """No token-shaped strings or secret values anywhere in the tree."""
        def _pat(*parts: str) -> str:  # keep token-shaped literals out of this file
            return "".join(parts)

        bad_patterns = (
            _pat("sb", "p_"),
            _pat("eyJ", "hbGciOi"),
            _pat("github", "_pat_"),
            _pat("BEGIN ", "PRIVATE KEY"),
            _pat("AK", "IA"),
            _pat("sk-", "ant"),
        )
        for p in REPO.rglob("*"):
            if not p.is_file() or ".git" in p.parts:
                continue
            if p.suffix not in (".py", ".md", ".json", ".toml", ".yml", ".yaml"):
                continue
            text = p.read_text(errors="ignore")
            for pat in bad_patterns:
                self.assertNotIn(pat, text, f"{p.relative_to(REPO)} contains {pat!r}")


class LoginHelpersTest(unittest.TestCase):
    """Offline tests for the kernel-side OAuth login helpers (no network)."""

    def test_login_exposed(self):
        self.assertIn("login", supabase_mod.__all__)
        self.assertTrue(callable(supabase_mod.login))

    def test_parse_resource_metadata(self):
        parse = supabase_mod._parse_resource_metadata
        h = ('Bearer error="invalid_request", error_description="No access token was provided", '
             'resource_metadata="https://mcp.supabase.com/.well-known/oauth-protected-resource/mcp"')
        self.assertEqual(
            parse(h),
            "https://mcp.supabase.com/.well-known/oauth-protected-resource/mcp",
        )
        self.assertIsNone(parse(None))
        self.assertIsNone(parse("Basic realm=x"))

    def test_pkce_pair(self):
        import base64
        import hashlib

        v, c = supabase_mod._pkce_pair()
        self.assertEqual(len(v), 43)
        self.assertEqual(len(c), 43)
        expect = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(c, expect)
        v2, c2 = supabase_mod._pkce_pair()
        self.assertNotEqual(v, v2)

    def test_b64url(self):
        self.assertEqual(supabase_mod._b64url(b"\xfb\xff"), "-_8")

    def test_patch_script_exists(self):
        self.assertTrue((REPO / "scripts" / "apply-host-patch.py").exists())


@unittest.skipUnless(HAS_RLM, "Prime Agent runtime (rlm) not available")
class RuntimeIntegrationTest(unittest.TestCase):
    """Auth/token behavior against a temp agent dir (no real credentials)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.agent_dir = Path(self._tmp.name)

        import rlm.mcp_base as mcp_base
        from unittest import mock

        self._patch = mock.patch.object(mcp_base, "_agent_dir", return_value=self.agent_dir)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        # auth_status/refresh resolve the agent dir with the module's own helper
        self._patch2 = mock.patch.object(supabase_mod, "_agent_dir", return_value=self.agent_dir)
        self._patch2.start()
        self.addCleanup(self._patch2.stop)
        self.addCleanup(self._tmp.cleanup)

    def _run(self, coro):
        import asyncio

        return asyncio.run(coro)

    def test_config(self):
        self.assertEqual(supabase.server, "supabase")
        self.assertEqual(supabase.url, SUPABASE_MCP_URL)
        self.assertIsInstance(supabase, SupabaseMcp)

    def test_not_enabled_without_credentials(self):
        from rlm.mcp_base import NotEnabled

        with self.assertRaises(NotEnabled):
            self._run(supabase._resolve_token())

    def test_reads_oauth_token(self):
        cred = {
            "type": "oauth",
            "access": "tok-123",
            "refresh": "r",
            "expires": int((time.time() + 3600) * 1000),
        }
        (self.agent_dir / "auth.json").write_text(json.dumps({"mcp:supabase": cred}))
        self.assertEqual(self._run(supabase._resolve_token()), "tok-123")

    def test_auth_status_no_creds(self):
        status = auth_status()
        self.assertFalse(status["enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
