from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from amun_coder_gh_app.client import GitHubError, UrllibClient
from amun_coder_gh_app.config import load_config
from amun_coder_gh_app.tools import execute_api, create_issue, issue_read, list_issues
from https_server import LocalHTTPSServer


class ToolIntegrationTests(unittest.TestCase):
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
        cls.env = {
            "AMUN_CODER_GH_APP_CLIENT_ID": "Iv1.example",
            "AMUN_CODER_GH_APP_INSTALLATION_ID": "123",
            "AMUN_CODER_GH_APP_PRIVATE_KEY_PATH": "app.pem",
        }
        cls.config = load_config(cls.env, home=home)
        cls.server = LocalHTTPSServer()
        cls.server.__enter__()
        cls.server.server.app_public_key = cls.private_key.public_key()
        cls.client = UrllibClient(cls.server.api_base, ssl_context=cls.server.client_context())

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)
        cls.home_temp.cleanup()

    def setUp(self) -> None:
        self.server.requests.clear()
        self.server.server.token_counter = 0
        self.audit_temp = tempfile.TemporaryDirectory()
        self.audit_log = Path(self.audit_temp.name) / "logs" / "github_app_audit.jsonl"

    def tearDown(self) -> None:
        self.audit_temp.cleanup()

    def execute(self, args: dict) -> dict:
        return execute_api(
            args,
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )

    def create_issue(self, title: str) -> dict:
        return json.loads(create_issue(
            {"owner": "example", "repo": "repo", "title": title},
            _config=self.config,
            _client=self.client,
            _audit_log=self.audit_log,
        ))

    def test_every_tool_call_mints_and_uses_a_fresh_repo_scoped_token(self) -> None:
        first = self.create_issue("one")
        second = self.create_issue("two")

        token_mints = [request for request in self.server.requests if "access_tokens" in request["path"]]
        api_calls = [request for request in self.server.requests if request["path"].startswith("/repos/")]
        self.assertEqual(len(token_mints), 2)
        self.assertEqual(len(api_calls), 2)
        self.assertNotEqual(api_calls[0]["headers"]["Authorization"], api_calls[1]["headers"]["Authorization"])
        for mint in token_mints:
            self.assertEqual(mint["body"], {"repositories": ["repo"]})
        self.assertTrue(first["success"])
        self.assertTrue(second["success"])
        self.assertEqual([call["body"]["title"] for call in api_calls], ["one", "two"])

    def test_successful_response_preserves_rate_limit_guidance(self) -> None:
        result = self.execute({"endpoint": "/repos/example/repo"})

        self.assertTrue(result["success"])
        self.assertEqual(result["rate_limit"], {
            "remaining": "4999",
            "reset_epoch": "1893456000",
        })

    def test_list_response_exposes_the_next_page(self) -> None:
        result = json.loads(list_issues(
            {"owner": "example", "repo": "repo"},
            _config=self.config,
            _client=self.client,
            _audit_log=self.audit_log,
        ))

        self.assertEqual(result["result"], [{"number": 1, "title": "first"}])
        self.assertTrue(result["has_more"])
        self.assertEqual(result["next_page"], "/repos/example/repo/issues?page=2&per_page=15")

    def test_list_response_can_request_a_later_page(self) -> None:
        result = json.loads(list_issues(
            {"owner": "example", "repo": "repo", "page": 2},
            _config=self.config,
            _client=self.client,
            _audit_log=self.audit_log,
        ))

        self.assertEqual(result["result"], [{"number": 2, "title": "second"}])
        self.assertFalse(result["has_more"])

    def test_internal_all_pages_follows_next_links_with_fresh_authentication(self) -> None:
        result = self.execute({"endpoint": "/repos/example/repo/issues", "all_pages": True})

        self.assertEqual(result["result"], [
            {"number": 1, "title": "first"},
            {"number": 2, "title": "second"},
        ])
        self.assertFalse(result["has_more"])
        self.assertNotIn("next_page", result)
        token_mints = [request for request in self.server.requests if "access_tokens" in request["path"]]
        page_calls = [request for request in self.server.requests if request["path"].startswith("/repos/example/repo/issues")]
        self.assertEqual(len(token_mints), 2)
        self.assertEqual(len(page_calls), 2)
        self.assertIn("page=2", page_calls[-1]["path"])
        self.assertNotEqual(page_calls[0]["headers"]["Authorization"], page_calls[1]["headers"]["Authorization"])

    def test_existing_issue_pruning_still_applies(self) -> None:
        result = self.execute({"endpoint": "/repos/example/repo/issues/42"})

        self.assertEqual(result["status_code"], 200)
        self.assertNotIn("node_id", result["result"])
        self.assertNotIn("avatar_url", result["result"]["user"])
        self.assertEqual(result["result"]["user"], {"login": "omar"})

    def test_create_issue_selects_original_github_field_names(self) -> None:
        result = self.create_issue("one")

        self.assertTrue(result["success"])
        self.assertEqual(result["result"], {
            "number": 7,
            "html_url": "https://example/repo/issues/7",
        })
        self.assertNotIn("issue_number", result["result"])
        self.assertNotIn("url", result["result"])
        self.assertNotIn("body", result["result"])
        self.assertNotIn("attribution", result)

    def test_audit_line_limit_blocks_calls_before_github(self) -> None:
        limit_message = "The audit.jsonl log reached the line limit, clear the audit log before u make another tool call"

        # 49 lines: still under the limit, call goes through.
        self.audit_log.parent.mkdir(parents=True, exist_ok=True)
        self.audit_log.write_text('{"n":1}\n' * 49)
        result = self.create_issue("one")
        self.assertTrue(result["success"])

        # One more call appends audit lines -> at the limit.
        calls_before = len(self.server.requests)
        result = self.create_issue("two")
        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["code"], "audit_limit")
        self.assertEqual(result["error"]["message"], limit_message)
        self.assertEqual(len(self.server.requests), calls_before)

        # Operator clears the log -> calls work again.
        self.audit_log.write_text("")
        result = self.create_issue("three")
        self.assertTrue(result["success"])

    def test_audit_log_contains_no_raw_credentials(self) -> None:
        self.execute({"endpoint": "/repos/example/repo/issues/42"})

        raw_log = self.audit_log.read_text()
        events = [json.loads(line) for line in raw_log.splitlines()]
        self.assertEqual({event["action"] for event in events}, {"token", "api"})
        self.assertTrue(all(event["outcome"] == "ok" for event in events))
        for request in self.server.requests:
            authorization = request["headers"].get("Authorization", "")
            self.assertNotIn(authorization.removeprefix("Bearer "), raw_log)
        self.assertNotIn("PRIVATE KEY", raw_log)

    def test_http_error_is_preserved_but_secrets_are_scrubbed(self) -> None:
        error = GitHubError(
            "Resource not accessible by integration",
            status_code=403,
            code="github_error",
            details={"token": "ghs_leaked_abcdefghijklmnop"},
            rate_limit={"remaining": "0", "reset_epoch": "1893456000", "retry_after_seconds": "120"},
        )
        with patch("amun_coder_gh_app.tools.execute_api", side_effect=error):
            raw = issue_read(
                {"method": "get", "owner": "example", "repo": "repo", "issue_number": 42},
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
            )

        result = json.loads(raw)
        self.assertFalse(result["success"])
        self.assertEqual(result["status_code"], 403)
        self.assertEqual(result["error"]["message"], "Resource not accessible by integration")
        self.assertEqual(result["rate_limit"], {
            "retry_after_seconds": "120",
            "remaining": "0",
            "reset_epoch": "1893456000",
        })
        self.assertNotIn("ghs_leaked_abcdefghijklmnop", raw)
        self.assertEqual(self.server.requests, [])

    def test_http_error_details_keep_the_errors_array(self) -> None:
        error = GitHubError(
            "Validation Failed",
            status_code=422,
            details={"message": "Validation Failed", "documentation_url": "https://docs.github.com", "errors": [{"field": "title"}]},
        )
        with patch("amun_coder_gh_app.tools.execute_api", side_effect=error):
            raw = issue_read(
                {"method": "get", "owner": "example", "repo": "repo", "issue_number": 42},
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
            )

        result = json.loads(raw)
        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["details"]["errors"], [{"field": "title"}])
        self.assertEqual(result["error"]["details"]["documentation_url"], "https://docs.github.com")

    def test_token_mint_failure_is_marked_with_its_stage(self) -> None:
        from amun_coder_gh_app.auth import GitHubAppAuth

        auth = GitHubAppAuth(self.config, audit_log=self.audit_log)
        mint_error = GitHubError("Validation Failed", status_code=422, details={"message": "Validation Failed"})
        with patch.object(GitHubAppAuth, "mint_installation_token", side_effect=mint_error):
            with self.assertRaises(GitHubError) as raised:
                auth.request("GET", "/repos/example/repo/issues")
        self.assertEqual(raised.exception.details["stage"], "token_mint")

    def test_error_result_includes_the_failure_stage(self) -> None:
        from amun_coder_gh_app.tools import _error_result

        mint = _error_result(GitHubError("v", details={"stage": "token_mint"}), endpoint="/repos/o/r/issues")
        self.assertEqual(mint["error"]["stage"], "token_mint")
        api = _error_result(GitHubError("v", details={}), endpoint="/repos/o/r/issues")
        self.assertEqual(api["error"]["stage"], "api_request")

    def test_invalid_number_is_rejected_before_any_network_request(self) -> None:
        raw = issue_read(
            {"method": "get", "owner": "example", "repo": "repo", "issue_number": 0},
            _config=self.config,
            _client=self.client,
            _audit_log=self.audit_log,
        )

        result = json.loads(raw)
        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["code"], "invalid_argument")
        self.assertEqual(self.server.requests, [])

    def test_large_error_response_is_also_bounded_and_keeps_status(self) -> None:
        error = GitHubError(
            "denied",
            status_code=422,
            details={"errors": ["x" * 30_000]},
        )
        with patch("amun_coder_gh_app.tools.execute_api", side_effect=error):
            raw = issue_read(
                {"method": "get", "owner": "example", "repo": "repo", "issue_number": 42},
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
            )

        result = json.loads(raw)
        self.assertFalse(result["success"])
        self.assertEqual(result["status_code"], 422)
        self.assertEqual(result["error"]["message"], "denied")
        self.assertLessEqual(len(raw), 20_000)


if __name__ == "__main__":
    unittest.main()
