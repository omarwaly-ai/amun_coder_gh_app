from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from amun_coder_gh_app.client import UrllibClient
from amun_coder_gh_app.config import load_config
from amun_coder_gh_app.tools import (
    add_issue_comment,
    create_issue,
    create_pull_request,
    create_pull_request_review,
    github_identity,
    issue_read,
    list_issues,
    list_pull_requests,
    merge_pull_request,
    pull_request_read,
)
from https_server import LocalHTTPSServer


class FocusedToolHTTPTests(unittest.TestCase):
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
        self.server.requests.clear()
        self.server.server.token_counter = 0
        self.server.server.pull_head_sha = "a" * 40
        self.audit_temp = tempfile.TemporaryDirectory()
        self.audit_log = Path(self.audit_temp.name) / "audit.jsonl"

    def tearDown(self) -> None:
        self.audit_temp.cleanup()

    def call(self, function, args: dict) -> dict:
        return json.loads(function(
            args,
            _config=self.config,
            _client=self.client,
            _audit_log=self.audit_log,
        ))

    def request_paths(self) -> list[str]:
        return [urlsplit(request["path"]).path for request in self.server.requests]

    def test_identity_returns_slug_permissions_and_repository_full_names(self) -> None:
        result = self.call(github_identity, {})

        self.assertTrue(result["success"])
        self.assertEqual(result["result"], {
            "slug": "my-app",
            "permissions": {"contents": "write"},
            "repositories": [{"full_name": "example/repo"}],
        })
        self.assertNotIn("rate_limit", result)
        self.assertEqual(self.request_paths(), [
            "/app",
            "/app/installations/123/access_tokens",
            "/app/installations/123/access_tokens",
            "/installation/repositories",
        ])

    def test_list_issues_prunes_nested_fields_and_sends_list_inputs(self) -> None:
        result = self.call(list_issues, {"owner": "example", "repo": "repo", "state": "closed"})

        self.assertEqual(result["result"], [{
            "number": 2,
            "title": "Closed issue",
            "state": "closed",
            "user": {"login": "alice"},
            "labels": [{"name": "bug"}],
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-02T00:00:00Z",
            "pull_request": {"html_url": "https://example/repo/pull/2"},
        }])
        list_request = self.server.requests[-1]
        query = parse_qs(urlsplit(list_request["path"]).query)
        self.assertEqual(query["state"], ["closed"])
        self.assertEqual(query["sort"], ["created"])
        self.assertEqual(query["direction"], ["desc"])
        self.assertEqual(query["per_page"], ["30"])
        self.assertNotIn("labels", query)
        self.assertNotIn("since", query)

    def test_issue_read_comments_follow_include_comments(self) -> None:
        issue_only = self.call(issue_read, {"method": "get", "owner": "example", "repo": "repo", "issue_number": 42})
        self.assertEqual(issue_only["result"]["number"], 42)
        self.assertNotIn("comments", issue_only["result"])
        self.assertNotIn("/repos/example/repo/issues/42/comments", self.request_paths())

        self.server.requests.clear()
        with_comments = self.call(issue_read, {
            "method": "get",
            "owner": "example",
            "repo": "repo",
            "issue_number": 42,
            "include_comments": True,
        })
        self.assertEqual(with_comments["result"]["issue"]["number"], 42)
        self.assertEqual(with_comments["result"]["comments"], [{
            "id": 88,
            "user": {"login": "reviewer"},
            "body": "Discussion",
            "created_at": "2026-01-01T00:00:00Z",
        }])
        self.assertIn("/repos/example/repo/issues/42/comments", self.request_paths())
        comments_request = self.server.requests[-1]
        self.assertEqual(parse_qs(urlsplit(comments_request["path"]).query)["per_page"], ["100"])

    def test_create_issue_http_response_uses_original_github_names(self) -> None:
        result = self.call(create_issue, {
            "owner": "example",
            "repo": "repo",
            "title": "Bug",
            "body": "Details",
        })

        self.assertEqual(self.server.requests[-1]["method"], "POST")
        self.assertEqual(self.server.requests[-1]["body"], {
            "title": "Bug",
            "body": "Details",
        })
        self.assertEqual(result["result"], {
            "number": 7,
            "html_url": "https://example/repo/issues/7",
        })

    def test_add_issue_comment_http_response_uses_original_github_names(self) -> None:
        result = self.call(add_issue_comment, {
            "owner": "example",
            "repo": "repo",
            "issue_number": 42,
            "body": "New comment",
        })

        self.assertEqual(self.server.requests[-1]["method"], "POST")
        self.assertEqual(self.server.requests[-1]["body"], {"body": "New comment"})
        self.assertEqual(result["result"], {
            "id": 89,
            "html_url": "https://example/repo/issues/42#issuecomment-89",
        })
        self.assertNotIn("comment_id", result["result"])
        self.assertNotIn("author", result["result"])

    def test_review_with_commit_id_http_checks_head_and_submits_review(self) -> None:
        sha = "a" * 40
        result = self.call(create_pull_request_review, {
            "owner": "example",
            "repo": "repo",
            "pull_number": 8,
            "event": "APPROVE",
            "commit_id": sha,
        })

        self.assertEqual(result["result"], {
            "id": 77,
            "state": "APPROVED",
            "html_url": "https://example/repo/pull/8#review-77",
        })
        self.assertEqual(self.server.requests[-1]["path"], "/repos/example/repo/pulls/8/reviews")
        self.assertEqual(self.server.requests[-1]["body"], {
            "event": "APPROVE",
            "commit_id": sha,
        })

    def test_review_without_commit_id_http_skips_head_fetch(self) -> None:
        result = self.call(create_pull_request_review, {
            "owner": "example",
            "repo": "repo",
            "pull_number": 8,
            "event": "APPROVE",
        })

        self.assertTrue(result["success"])
        self.assertEqual(self.server.requests[-1]["path"], "/repos/example/repo/pulls/8/reviews")
        self.assertEqual(self.server.requests[-1]["body"], {"event": "APPROVE"})
        paths = self.request_paths()
        self.assertNotIn("/repos/example/repo/pulls/8", paths[:-1])

    def test_review_http_stale_head_never_submits_review(self) -> None:
        self.server.server.pull_head_sha = "b" * 40

        result = self.call(create_pull_request_review, {
            "owner": "example",
            "repo": "repo",
            "pull_number": 8,
            "event": "APPROVE",
            "commit_id": "a" * 40,
        })

        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["code"], "stale_head")
        self.assertNotIn("/repos/example/repo/pulls/8/reviews", self.request_paths())

    def test_merge_http_sends_optional_fields_and_returns_original_names(self) -> None:
        sha = "a" * 40
        result = self.call(merge_pull_request, {
            "owner": "example",
            "repo": "repo",
            "pull_number": 8,
            "merge_method": "rebase",
            "commit_title": "Rebase merge",
            "sha": sha,
        })

        self.assertEqual(self.server.requests[-1]["method"], "PUT")
        self.assertEqual(self.server.requests[-1]["body"], {
            "sha": sha,
            "merge_method": "rebase",
            "commit_title": "Rebase merge",
        })
        self.assertEqual(result["result"], {
            "merged": True,
            "message": "Merged",
            "sha": sha,
        })

    def test_list_pull_requests_http_returns_head_sha(self) -> None:
        result = self.call(list_pull_requests, {"owner": "example", "repo": "repo"})

        self.assertEqual(result["result"], [{
            "number": 8,
            "title": "Add feature",
            "head": {"ref": "feature", "sha": "a" * 40},
            "base": {"ref": "main", "sha": "b" * 40},
        }])

    def test_pull_request_read_http_returns_head_and_base(self) -> None:
        result = self.call(pull_request_read, {
            "method": "get",
            "owner": "example",
            "repo": "repo",
            "pull_number": 8,
        })

        self.assertEqual(result["result"]["head"], {"sha": "a" * 40})

    def test_create_pull_request_http_sends_title_head_base(self) -> None:
        result = self.call(create_pull_request, {
            "owner": "example",
            "repo": "repo",
            "title": "Add feature",
            "head": "feature",
            "base": "main",
        })

        self.assertEqual(self.server.requests[-1]["method"], "POST")
        self.assertEqual(self.server.requests[-1]["body"], {
            "title": "Add feature",
            "head": "feature",
            "base": "main",
        })
        self.assertEqual(result["result"], {
            "id": 900,
            "number": 9,
            "html_url": "https://example/repo/pull/9",
        })


if __name__ == "__main__":
    unittest.main()
