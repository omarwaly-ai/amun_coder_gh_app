from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from amun_coder_gh_app import tools
from amun_coder_gh_app.client import HttpResponse


class FocusedToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = object()
        self.client = object()
        self.audit_temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.audit_temp.cleanup)
        self.audit_log = Path(self.audit_temp.name) / "audit.jsonl"

    def invoke(self, name: str, args: dict, responses: list[dict]):
        function = getattr(tools, name, None)
        self.assertTrue(callable(function), f"{name} is not implemented")
        with patch.object(tools, "execute_api", side_effect=responses) as execute:
            raw = function(
                args,
                _config=self.config,
                _client=self.client,
                _audit_log=self.audit_log,
            )
        return json.loads(raw), execute

    def test_identity_uses_app_jwt_and_preserves_github_field_names(self) -> None:
        function = getattr(tools, "github_identity", None)
        self.assertTrue(callable(function), "github_identity is not implemented")
        auth = Mock()
        auth.app_request.return_value = HttpResponse(200, {"slug": "amun-coder", "name": "drop"})
        auth.mint_installation_token.return_value = Mock(permissions={"contents": "write", "issues": "write"})
        responses = [{
            "success": True,
            "status_code": 200,
            "result": {"repositories": [{"full_name": "owner/repo"}]},
        }]
        with (
            patch.object(tools, "GitHubAppAuth", return_value=auth),
            patch.object(tools, "execute_api", side_effect=responses) as execute,
        ):
            raw = function({}, _config=self.config, _client=self.client, _audit_log=self.audit_log)

        result = json.loads(raw)
        auth.app_request.assert_called_once_with("GET", "/app")
        auth.mint_installation_token.assert_called_once_with()
        execute.assert_called_once_with(
            {
                "endpoint": "/installation/repositories",
                "method": "GET",
                "params": {"per_page": 100},
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertEqual(result["result"], {
            "slug": "amun-coder",
            "permissions": {"contents": "write", "issues": "write"},
            "repositories": [{"full_name": "owner/repo"}],
        })
        self.assertNotIn("rate_limit", result)
        self.assertNotIn("app_slug", result["result"])
        self.assertNotIn("accessible_repos", result["result"])

    def test_list_issues_uses_reference_inputs_and_preserves_github_field_names(self) -> None:
        issue = {
            "number": 1,
            "title": "Issue",
            "state": "closed",
            "user": {"login": "alice"},
            "labels": [{"name": "bug"}],
            "created_at": "created",
            "updated_at": "updated",
            "pull_request": {"html_url": "https://example/pr/1"},
        }
        result, execute = self.invoke(
            "list_issues",
            {
                "owner": "owner",
                "repo": "repo",
                "state": "closed",
                "labels": "bug",
                "sort": "updated",
                "direction": "asc",
                "since": "2026-01-01T00:00:00Z",
                "per_page": 75,
                "page": 2,
            },
            [{"success": True, "status_code": 200, "result": [issue]}],
        )

        execute.assert_called_once_with(
            {
                "endpoint": "/repos/owner/repo/issues",
                "method": "GET",
                "params": {
                    "state": "closed",
                    "sort": "updated",
                    "direction": "asc",
                    "per_page": 75,
                    "page": 2,
                    "labels": "bug",
                    "since": "2026-01-01T00:00:00Z",
                },
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertEqual(result["result"], [issue])
        self.assertNotIn("issues", result)
        self.assertNotIn("attribution", result)

    def test_issue_read_fetches_comments_only_when_requested(self) -> None:
        for include_comments, supplied in ((False, False), (False, True), (True, True)):
            with self.subTest(include_comments=include_comments, supplied=supplied):
                args = {"method": "get", "owner": "owner", "repo": "repo", "issue_number": 42}
                if supplied:
                    args["include_comments"] = include_comments
                responses = [{"success": True, "status_code": 200, "result": {"number": 42}}]
                if include_comments:
                    responses.append({"success": True, "status_code": 200, "result": [{"id": 9}]})
                result, execute = self.invoke("issue_read", args, responses)

                expected_calls = 2 if include_comments else 1
                self.assertEqual(execute.call_count, expected_calls)
                issue_call = execute.call_args_list[0]
                self.assertEqual(issue_call.args[0], {
                    "endpoint": "/repos/owner/repo/issues/42",
                    "method": "GET",
                })
                self.assertEqual(result["result"], {"number": 42} if not include_comments else {
                    "issue": {"number": 42},
                    "comments": [{"id": 9}],
                })
                if include_comments:
                    comments_call = execute.call_args_list[1]
                    self.assertEqual(comments_call.args[0], {
                        "endpoint": "/repos/owner/repo/issues/42/comments",
                        "method": "GET",
                        "params": {"per_page": 100},
                    })

    def test_issue_read_rejects_non_get_methods(self) -> None:
        result, execute = self.invoke(
            "issue_read",
            {"method": "get_comments", "owner": "owner", "repo": "repo", "issue_number": 42},
            [],
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["code"], "invalid_argument")
        execute.assert_not_called()

    def test_create_issue_uses_fixed_request_and_preserves_github_field_names(self) -> None:
        issue = {"id": 500, "number": 5, "html_url": "https://example/issues/5"}
        result, execute = self.invoke(
            "create_issue",
            {"owner": "owner", "repo": "repo", "title": "Bug", "body": "Details"},
            [{"success": True, "status_code": 201, "result": issue}],
        )

        execute.assert_called_once_with(
            {
                "endpoint": "/repos/owner/repo/issues",
                "method": "POST",
                "body": {"title": "Bug", "body": "Details"},
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertEqual(result["result"], issue)
        self.assertNotIn("issue_number", result["result"])
        self.assertNotIn("url", result["result"])

    def test_add_issue_comment_uses_fixed_request_and_preserves_github_field_names(self) -> None:
        comment = {"id": 99, "html_url": "https://example/comment/99"}
        result, execute = self.invoke(
            "add_issue_comment",
            {"owner": "owner", "repo": "repo", "issue_number": 5, "body": "Comment"},
            [{"success": True, "status_code": 201, "result": comment}],
        )

        execute.assert_called_once_with(
            {
                "endpoint": "/repos/owner/repo/issues/5/comments",
                "method": "POST",
                "body": {"body": "Comment"},
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertEqual(result["result"], comment)
        self.assertNotIn("comment_id", result["result"])
        self.assertNotIn("author", result["result"])

    def test_review_with_commit_id_checks_live_head_and_preserves_github_field_names(self) -> None:
        sha = "a" * 40
        responses = [
            {"success": True, "status_code": 200, "result": {"head": {"sha": sha}}},
            {
                "success": True,
                "status_code": 200,
                "result": {"id": 7, "state": "APPROVED", "html_url": "https://example/review/7"},
            },
        ]
        result, execute = self.invoke(
            "create_pull_request_review",
            {
                "owner": "owner",
                "repo": "repo",
                "pull_number": 8,
                "event": "COMMENT",
                "body": "Approved",
                "commit_id": sha,
            },
            responses,
        )

        self.assertEqual(execute.call_count, 2)
        self.assertEqual(execute.call_args_list[0].args[0], {
            "endpoint": "/repos/owner/repo/pulls/8",
            "method": "GET",
        })
        self.assertEqual(execute.call_args_list[1].args[0], {
            "endpoint": "/repos/owner/repo/pulls/8/reviews",
            "method": "POST",
            "body": {"event": "COMMENT", "body": "Approved", "commit_id": sha},
        })
        self.assertEqual(result["result"], {"id": 7, "state": "APPROVED", "html_url": "https://example/review/7"})
        self.assertNotIn("review_id", result["result"])

    def test_review_accepts_64_character_sha256_commit_id(self) -> None:
        sha = "a" * 64
        responses = [
            {"success": True, "status_code": 200, "result": {"head": {"sha": sha}}},
            {
                "success": True,
                "status_code": 200,
                "result": {"id": 7, "state": "APPROVED", "html_url": "https://example/review/7"},
            },
        ]
        result, execute = self.invoke(
            "create_pull_request_review",
            {
                "owner": "owner",
                "repo": "repo",
                "pull_number": 8,
                "event": "COMMENT",
                "body": "Approved",
                "commit_id": sha,
            },
            responses,
        )

        self.assertEqual(execute.call_count, 2)
        self.assertEqual(execute.call_args_list[1].args[0], {
            "endpoint": "/repos/owner/repo/pulls/8/reviews",
            "method": "POST",
            "body": {"event": "COMMENT", "body": "Approved", "commit_id": sha},
        })
        self.assertTrue(result["success"])

    def test_review_rejects_malformed_sha_before_github(self) -> None:
        result, execute = self.invoke(
            "create_pull_request_review",
            {
                "owner": "owner",
                "repo": "repo",
                "pull_number": 8,
                "event": "APPROVE",
                "body": "Approved",
                "commit_id": "abc123",
            },
            [],
        )

        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["code"], "invalid_argument")
        execute.assert_not_called()

    def test_review_without_commit_id_skips_head_fetch(self) -> None:
        result, execute = self.invoke(
            "create_pull_request_review",
            {"owner": "owner", "repo": "repo", "pull_number": 8, "event": "COMMENT"},
            [{"success": True, "status_code": 200, "result": {"id": 7, "state": "APPROVED"}}],
        )

        execute.assert_called_once_with(
            {
                "endpoint": "/repos/owner/repo/pulls/8/reviews",
                "method": "POST",
                "body": {"event": "COMMENT"},
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertTrue(result["success"])

    def test_review_without_event_is_rejected_before_any_request(self) -> None:
        with patch.object(tools, "append_audit") as audit:
            result, execute = self.invoke(
                "create_pull_request_review",
                {"owner": "owner", "repo": "repo", "pull_number": 8},
                [],
            )
        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["code"], "invalid_argument")
        self.assertIn("event is required", result["error"]["message"])
        execute.assert_not_called()
        audit.assert_called_once()
        self.assertEqual(audit.call_args.kwargs["method"], "LOCAL")

    def test_review_rejects_stale_head_before_submitting_review(self) -> None:
        result, execute = self.invoke(
            "create_pull_request_review",
            {"owner": "owner", "repo": "repo", "pull_number": 8, "event": "COMMENT", "commit_id": "a" * 40},
            [{"success": True, "status_code": 200, "result": {"head": {"sha": "b" * 40}}}],
        )

        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["code"], "stale_head")
        self.assertEqual(execute.call_count, 1)

    def test_review_requires_body_for_comment_and_request_changes(self) -> None:
        for event in ("COMMENT", "REQUEST_CHANGES"):
            with self.subTest(event=event):
                result, execute = self.invoke(
                    "create_pull_request_review",
                    {"owner": "owner", "repo": "repo", "pull_number": 8, "event": event},
                    [],
                )
                self.assertFalse(result["success"])
                self.assertEqual(result["error"]["code"], "invalid_argument")
                execute.assert_not_called()

    def test_merge_sends_optional_fields_only_when_provided(self) -> None:
        sha = "c" * 40
        merge = {"merged": True, "message": "Merged", "sha": "d" * 40}
        result, execute = self.invoke(
            "merge_pull_request",
            {
                "owner": "owner",
                "repo": "repo",
                "pull_number": 8,
                "merge_method": "merge",
                "commit_title": "Merge PR",
                "commit_message": "Details",
                "sha": sha,
            },
            [{"success": True, "status_code": 200, "result": merge}],
        )

        execute.assert_called_once_with(
            {
                "endpoint": "/repos/owner/repo/pulls/8/merge",
                "method": "PUT",
                "body": {"sha": sha, "merge_method": "merge", "commit_title": "Merge PR", "commit_message": "Details"},
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertEqual(result["result"], merge)
        self.assertNotIn("url", result["result"])

    def test_merge_without_sha_sends_no_sha_and_no_forced_method(self) -> None:
        result, execute = self.invoke(
            "merge_pull_request",
            {"owner": "owner", "repo": "repo", "pull_number": 8},
            [{"success": True, "status_code": 200, "result": {"merged": True}}],
        )

        execute.assert_called_once_with(
            {
                "endpoint": "/repos/owner/repo/pulls/8/merge",
                "method": "PUT",
                "body": {},
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertTrue(result["success"])

    def test_list_pull_requests_passes_filters_and_returns_head_sha(self) -> None:
        pr = {"number": 8, "title": "PR", "head": {"ref": "feature", "sha": "a" * 40}}
        result, execute = self.invoke(
            "list_pull_requests",
            {"owner": "owner", "repo": "repo", "state": "all", "head": "owner:feature", "base": "main", "page": 3},
            [{"success": True, "status_code": 200, "result": [pr]}],
        )

        execute.assert_called_once_with(
            {
                "endpoint": "/repos/owner/repo/pulls",
                "method": "GET",
                "params": {
                    "state": "all",
                    "sort": "created",
                    "direction": "desc",
                    "per_page": 30,
                    "page": 3,
                    "head": "owner:feature",
                    "base": "main",
                },
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertEqual(result["result"][0]["head"]["sha"], "a" * 40)

    def test_pull_request_read_returns_head_sha(self) -> None:
        pr = {"number": 8, "head": {"ref": "feature", "sha": "a" * 40}, "base": {"ref": "main", "sha": "b" * 40}}
        result, execute = self.invoke(
            "pull_request_read",
            {"method": "get", "owner": "owner", "repo": "repo", "pull_number": 8},
            [{"success": True, "status_code": 200, "result": pr}],
        )

        execute.assert_called_once_with(
            {"endpoint": "/repos/owner/repo/pulls/8", "method": "GET"},
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertEqual(result["result"]["head"]["sha"], "a" * 40)

    def test_create_pull_request_sends_title_head_base(self) -> None:
        pr = {"id": 900, "number": 9, "html_url": "https://example/pull/9"}
        result, execute = self.invoke(
            "create_pull_request",
            {"owner": "owner", "repo": "repo", "title": "PR", "head": "feature", "base": "main", "draft": True},
            [{"success": True, "status_code": 201, "result": pr}],
        )

        execute.assert_called_once_with(
            {
                "endpoint": "/repos/owner/repo/pulls",
                "method": "POST",
                "body": {"title": "PR", "head": "feature", "base": "main", "draft": True},
            },
            config=self.config,
            client=self.client,
            audit_log=self.audit_log,
        )
        self.assertEqual(result["result"], pr)

    def test_invalid_arguments_stop_before_github_requests(self) -> None:
        cases = [
            ("list_issues", {"repo": "repo"}),
            ("issue_read", {"method": "get", "owner": "owner", "repo": "repo", "issue_number": 0}),
            ("issue_read", {"method": "get", "owner": "owner", "repo": "repo", "issue_number": 1.9}),
            ("issue_read", {"method": "get", "owner": "owner", "repo": "repo", "issue_number": True}),
            ("create_issue", {"owner": "owner", "repo": "repo", "title": ""}),
            ("add_issue_comment", {"owner": "owner", "repo": "repo", "issue_number": 1, "body": ""}),
            ("create_pull_request_review", {"owner": "owner", "repo": "repo", "pull_number": 1, "event": "APPROVE", "commit_id": "short"}),
            ("create_pull_request_review", {"owner": "owner", "repo": "repo", "pull_number": 1, "event": "INVALID"}),
            ("merge_pull_request", {"owner": "owner", "repo": "repo", "pull_number": 1, "sha": "z" * 40}),
            ("merge_pull_request", {"owner": "owner", "repo": "repo", "pull_number": 1, "merge_method": "invalid"}),
            ("list_issues", {"owner": "owner", "repo": "repo", "per_page": "abc"}),
            ("create_pull_request", {"owner": "owner", "repo": "repo", "title": "PR", "head": "", "base": "main"}),
            ("pull_request_read", {"method": "get_diff", "owner": "owner", "repo": "repo", "pull_number": 1}),
        ]
        for name, args in cases:
            with self.subTest(tool=name, args=args), patch.object(tools, "append_audit"):
                result, execute = self.invoke(name, args, [])
                self.assertFalse(result["success"])
                expected_code = "invalid_repo" if name == "list_issues" and args == {"repo": "repo"} else "invalid_argument"
                self.assertEqual(result["error"]["code"], expected_code)
                execute.assert_not_called()

    def test_rejected_local_validation_is_audited(self) -> None:
        with patch.object(tools, "append_audit") as audit:
            result, execute = self.invoke("list_issues", {"repo": "repo"}, [])
        self.assertFalse(result["success"])
        execute.assert_not_called()
        audit.assert_called_once()
        self.assertEqual(audit.call_args.kwargs["outcome"], "configuration_error")
        self.assertEqual(audit.call_args.kwargs["method"], "LOCAL")

    def test_stale_head_rejection_is_audited(self) -> None:
        with patch.object(tools, "append_audit") as audit:
            result, execute = self.invoke(
                "create_pull_request_review",
                {"owner": "owner", "repo": "repo", "pull_number": 8, "event": "COMMENT", "commit_id": "a" * 40},
                [{"success": True, "status_code": 200, "result": {"head": {"sha": "b" * 40}}}],
            )
        self.assertEqual(result["error"]["code"], "stale_head")
        execute.assert_called_once()  # only the head probe
        audit.assert_called_once()
        self.assertEqual(audit.call_args.kwargs["method"], "LOCAL")

    def test_invalid_list_options_are_rejected_not_silently_defaulted(self) -> None:
        cases = [
            ("list_issues", {"owner": "owner", "repo": "repo", "state": "weird"}),
            ("list_issues", {"owner": "owner", "repo": "repo", "sort": "weird"}),
            ("list_issues", {"owner": "owner", "repo": "repo", "direction": "weird"}),
            ("list_pull_requests", {"owner": "owner", "repo": "repo", "state": "weird"}),
            ("list_pull_requests", {"owner": "owner", "repo": "repo", "sort": "weird"}),
            ("list_pull_requests", {"owner": "owner", "repo": "repo", "direction": "weird"}),
        ]
        for name, args in cases:
            with self.subTest(tool=name, args=args):
                result, execute = self.invoke(name, args, [])
                self.assertFalse(result["success"])
                self.assertEqual(result["error"]["code"], "invalid_argument")
                execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
