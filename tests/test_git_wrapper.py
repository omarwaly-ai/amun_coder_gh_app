from __future__ import annotations

import base64
import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from amun_coder_gh_app.client import UrllibClient
from amun_coder_gh_app.config import load_config
from amun_coder_gh_app.git_wrapper import main, repo_from_remote_url
from https_server import LocalHTTPSServer


class GitWrapperTests(unittest.TestCase):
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
        self.root = Path(self.tempdir.name)
        self.audit_log = self.root / "audit.jsonl"
        self.record = self.root / "git-record.json"
        self.config_record = self.root / "git-config-record.json"
        self.fake_git = self.root / "git"
        self.fake_git.write_text(f"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
if 'config' in sys.argv and '--get' in sys.argv:
    Path({str(self.config_record)!r}).write_text(json.dumps(sys.argv[1:]))
    remote = 'upstream' if 'remote.upstream.url' in sys.argv else 'repo'
    print(f'https://github.com/example/{{remote}}.git')
    raise SystemExit(0)
record = {{'argv': sys.argv[1:], 'env': {{k: v for k, v in os.environ.items() if k.startswith('GIT_')}}}}
Path({str(self.record)!r}).write_text(json.dumps(record))
print('git-ok')
raise SystemExit(7)
""")
        self.fake_git.chmod(0o700)
        self.server.requests.clear()
        self.server.server.token_counter = 0

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def run_wrapper(self, args: list[str]) -> tuple[int, str, str, dict]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = main(
                args,
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
                _git_executable=str(self.fake_git),
            )
        recorded = json.loads(self.record.read_text())
        return exit_code, stdout.getvalue(), stderr.getvalue(), recorded

    def test_clone_uses_environment_auth_and_app_commit_identity(self) -> None:
        exit_code, stdout, stderr, recorded = self.run_wrapper(["clone", "https://github.com/example/repo.git"])

        self.assertEqual(exit_code, 7)
        self.assertEqual(stdout, "git-ok\n")
        self.assertEqual(stderr, "")
        env = recorded["env"]
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraheader")
        basic = env["GIT_CONFIG_VALUE_0"].rsplit(" ", 1)[-1]
        git_token = base64.b64decode(basic).decode().split(":", 1)[1]
        self.assertTrue(git_token.startswith("ghs_"))
        self.assertNotIn(git_token, stdout + stderr)
        self.assertTrue(all(git_token not in argument for argument in recorded["argv"]))
        self.assertEqual(env["GIT_AUTHOR_NAME"], "my-app[bot]")
        self.assertEqual(env["GIT_COMMITTER_NAME"], "my-app[bot]")
        self.assertEqual(env["GIT_AUTHOR_EMAIL"], "456+my-app[bot]@users.noreply.github.com")
        self.assertEqual(env["GIT_COMMITTER_EMAIL"], "456+my-app[bot]@users.noreply.github.com")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

        token_mints = [request for request in self.server.requests if "access_tokens" in request["path"]]
        self.assertEqual(len(token_mints), 2)
        self.assertTrue(all(request["body"] == {"repositories": ["repo"]} for request in token_mints))
        user_lookup = next(request for request in self.server.requests if request["path"].startswith("/users/"))
        self.assertNotEqual(user_lookup["headers"]["Authorization"], f"Bearer {git_token}")

    def test_push_reads_origin_and_never_puts_token_on_command_line(self) -> None:
        _, stdout, stderr, recorded = self.run_wrapper(["push", "origin", "main"])

        self.assertEqual(recorded["argv"], ["push", "origin", "main"])
        all_output = stdout + stderr + json.dumps(recorded["argv"])
        self.assertNotIn("ghs_", all_output)
        mints = [request for request in self.server.requests if "access_tokens" in request["path"]]
        self.assertTrue(all(request["body"] == {"repositories": ["repo"]} for request in mints))

    def test_git_global_options_and_named_remote_select_the_correct_repository(self) -> None:
        _, _, _, recorded = self.run_wrapper(["-C", "worktree", "push", "upstream", "main"])

        self.assertEqual(json.loads(self.config_record.read_text()), ["-C", "worktree", "config", "--get", "remote.upstream.url"])
        self.assertEqual(recorded["argv"], ["-C", "worktree", "push", "upstream", "main"])
        mints = [request for request in self.server.requests if "access_tokens" in request["path"]]
        self.assertTrue(all(request["body"] == {"repositories": ["upstream"]} for request in mints))

    def test_inherited_git_environment_config_is_preserved(self) -> None:
        with patch.dict("os.environ", {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "user.useConfigOnly",
            "GIT_CONFIG_VALUE_0": "true",
        }):
            _, _, _, recorded = self.run_wrapper(["push", "origin", "main"])

        env = recorded["env"]
        self.assertEqual(env["GIT_CONFIG_COUNT"], "2")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "user.useConfigOnly")
        self.assertEqual(env["GIT_CONFIG_VALUE_0"], "true")
        self.assertEqual(env["GIT_CONFIG_KEY_1"], "http.https://github.com/.extraheader")

    def test_real_git_commit_uses_the_app_bot_identity(self) -> None:
        git = shutil.which("git")
        if not git:
            self.skipTest("git is not installed")
        repo = self.root / "real-repo"
        subprocess.run([git, "init", str(repo)], check=True, capture_output=True)
        subprocess.run([git, "-C", str(repo), "config", "remote.origin.url", "https://github.com/example/repo.git"], check=True)
        (repo / "file.txt").write_text("content")
        subprocess.run([git, "-C", str(repo), "add", "file.txt"], check=True)

        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = main(
                ["-C", str(repo), "commit", "-m", "bot commit"],
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
                _git_executable=git,
            )

        self.assertEqual(exit_code, 0, stderr.getvalue())
        identity = subprocess.run(
            [git, "-C", str(repo), "log", "-1", "--format=%an|%ae|%cn|%ce"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(
            identity,
            "my-app[bot]|456+my-app[bot]@users.noreply.github.com|my-app[bot]|456+my-app[bot]@users.noreply.github.com",
        )
        self.assertNotIn("ghs_", stdout.getvalue() + stderr.getvalue())

    def test_only_github_https_remotes_are_accepted(self) -> None:
        self.assertEqual(repo_from_remote_url("https://github.com/Owner/Repo.git"), ("Owner", "Repo"))
        for remote in ("git@github.com:Owner/Repo.git", "https://www.github.com/Owner/Repo.git", "https://example.com/Owner/Repo.git"):
            with self.subTest(remote=remote):
                with self.assertRaises(ValueError):
                    repo_from_remote_url(remote)


if __name__ == "__main__":
    unittest.main()
