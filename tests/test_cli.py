from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from amun_coder_gh_app.cli import main
from amun_coder_gh_app.client import UrllibClient
from amun_coder_gh_app.config import load_config
from https_server import LocalHTTPSServer


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.home_temp = tempfile.TemporaryDirectory()
        home = Path(cls.home_temp.name)
        secrets = home / "secrets"
        secrets.mkdir()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        key_path = secrets / "app.pem"
        key_path.write_bytes(cls.private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        cls.config = load_config({
            "AMUN_CODER_GH_APP_CLIENT_ID": "Iv1.example",
            "AMUN_CODER_GH_APP_INSTALLATION_ID": "123",
            "AMUN_CODER_GH_APP_PRIVATE_KEY_PATH": "app.pem",
        }, home=home)
        cls.server = LocalHTTPSServer()
        cls.server.__enter__()
        cls.server.server.app_public_key = cls.private_key.public_key()
        cls.client = UrllibClient(cls.server.api_base, ssl_context=cls.server.client_context())

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)
        cls.home_temp.cleanup()

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.audit_log = Path(self.tempdir.name) / "audit.jsonl"
        self.server.requests.clear()
        self.server.server.token_counter = 0

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_check_verifies_app_token_and_repo_without_secret_output(self) -> None:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = main(
                ["check", "--repo", "example/repo"],
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
            )

        self.assertEqual(exit_code, 0, stderr.getvalue())
        result = json.loads(stdout.getvalue())
        self.assertTrue(result["success"])
        self.assertEqual(result["app"]["slug"], "my-app")
        self.assertEqual(result["token"]["token_mask"], "ghs_****wxyz")
        self.assertEqual(result["token"]["expires_at"], "2026-12-07T12:00:00Z")
        self.assertEqual(result["repository"]["full_name"], "example/repo")
        token_mints = [request for request in self.server.requests if "access_tokens" in request["path"]]
        self.assertEqual(len(token_mints), 2)
        self.assertTrue(all(request["body"] == {"repositories": ["repo"]} for request in token_mints))
        all_output = stdout.getvalue() + stderr.getvalue()
        for request in self.server.requests:
            credential = request["headers"].get("Authorization", "").removeprefix("Bearer ")
            self.assertNotIn(credential, all_output)
        self.assertNotIn("app.pem", all_output)
        self.assertNotIn("PRIVATE KEY", all_output)

    def test_invalid_repo_fails_before_network(self) -> None:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = main(
                ["check", "--repo", "not-a-repo"],
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("OWNER/REPO", stderr.getvalue())
        self.assertEqual(self.server.requests, [])

    def test_git_subcommand_forwards_to_the_git_wrapper(self) -> None:
        with patch("amun_coder_gh_app.cli.git_main", return_value=7) as wrapper:
            exit_code = main(
                ["git", "-C", "worktree", "push", "origin", "main"],
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
            )

        self.assertEqual(exit_code, 7)
        self.assertEqual(wrapper.call_args.args[0], ["-C", "worktree", "push", "origin", "main"])
        self.assertIs(wrapper.call_args.kwargs["_config"], self.config)
        self.assertIs(wrapper.call_args.kwargs["_client"], self.client)
        self.assertEqual(wrapper.call_args.kwargs["_audit_log"], self.audit_log)


if __name__ == "__main__":
    unittest.main()
