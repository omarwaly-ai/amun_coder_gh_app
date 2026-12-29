from __future__ import annotations

import json
import unittest

from amun_coder_gh_app.prune import prune_response


class PruneTests(unittest.TestCase):
    def test_issue_response_keeps_only_agent_useful_fields(self) -> None:
        payload = {
            "number": 42,
            "title": "Login is broken",
            "body": "Users cannot sign in.",
            "state": "open",
            "state_reason": None,
            "user": {"login": "omar", "avatar_url": "https://example/avatar"},
            "closed_by": {"login": "maintainer", "node_id": "U_1"},
            "labels": [{"name": "bug", "description": "Broken behavior", "color": "ff0000"}],
            "assignees": [{"login": "agent", "node_id": "U_2"}],
            "milestone": {"title": "v1", "number": 9},
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-02T00:00:00Z",
            "closed_at": None,
            "comments": 3,
            "html_url": "https://github.com/owner/repo/issues/42",
            "node_id": "I_42",
            "reactions": {"total_count": 100},
        }

        result = prune_response(payload, "/repos/owner/repo/issues/42?foo=bar", "GET")

        self.assertEqual(result, {
            "number": 42,
            "title": "Login is broken",
            "body": "Users cannot sign in.",
            "state": "open",
            "state_reason": None,
            "user": {"login": "omar"},
            "closed_by": {"login": "maintainer"},
            "labels": [{"name": "bug", "description": "Broken behavior"}],
            "assignees": [{"login": "agent"}],
            "milestone": {"title": "v1"},
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-02T00:00:00Z",
            "closed_at": None,
            "comments": 3,
            "html_url": "https://github.com/owner/repo/issues/42",
            "reactions": {"total_count": 100},
        })

    def test_fallback_recursively_removes_noise_and_collapses_actors(self) -> None:
        payload = {
            "node_id": "X_1",
            "html_url": "https://github.com/owner/repo",
            "user": {"login": "omar", "avatar_url": "https://example/avatar"},
            "nested": {
                "_links": {"self": "https://example"},
                "actor": {"name": "automation", "site_admin": True},
            },
            "items": [{
                "gravatar_id": "noise",
                "sender": {"login": "sender"},
                "body_html": "<p>duplicate</p>",
                "body": "useful",
            }],
        }

        result = prune_response(payload, "/repos/owner/repo")

        self.assertEqual(result, {
            "html_url": "https://github.com/owner/repo",
            "user": "omar",
            "nested": {"actor": "automation"},
            "items": [{"sender": "sender", "body": "useful"}],
        })

    def test_all_remaining_endpoint_allowlists(self) -> None:
        cases = [
            (
                "/repos/o/r/issues/1/comments",
                [{"id": 1, "user": {"login": "a", "node_id": "U"}, "body": "b", "created_at": "c", "updated_at": "u", "html_url": "drop"}],
                [{"id": 1, "user": {"login": "a"}, "body": "b", "created_at": "c", "updated_at": "u"}],
            ),
            (
                "/repos/o/r/pulls/1/comments",
                [{"id": 2, "in_reply_to_id": 1, "pull_request_review_id": 3, "user": {"login": "a"}, "body": "b", "created_at": "c", "updated_at": "u", "path": "a.py", "line": 4, "side": "RIGHT", "start_line": 2, "start_side": "RIGHT", "diff_hunk": "@@", "commit_id": "new", "original_commit_id": "old", "position": 99}],
                [{"id": 2, "in_reply_to_id": 1, "pull_request_review_id": 3, "user": {"login": "a"}, "body": "b", "created_at": "c", "updated_at": "u", "path": "a.py", "line": 4, "side": "RIGHT", "start_line": 2, "start_side": "RIGHT", "diff_hunk": "@@", "commit_id": "new", "original_commit_id": "old"}],
            ),
            (
                "/repos/o/r/pulls/1/reviews",
                [{"id": 3, "user": {"login": "a"}, "state": "APPROVED", "body": "b", "submitted_at": "s", "commit_id": "c", "html_url": "drop"}],
                [{"id": 3, "user": {"login": "a"}, "state": "APPROVED", "body": "b", "submitted_at": "s", "commit_id": "c"}],
            ),
            (
                "/repos/o/r/commits/abc/check-runs",
                {"total_count": 1, "check_runs": [{"id": 4, "name": "test", "status": "completed", "conclusion": "failure", "output": {"title": "t", "summary": "s", "text": "drop"}, "annotations_count": 2, "head_sha": "abc", "started_at": "s", "completed_at": "c", "html_url": "keep", "details_url": "drop"}]},
                {"total_count": 1, "check_runs": [{"id": 4, "name": "test", "status": "completed", "conclusion": "failure", "output": {"title": "t", "summary": "s"}, "annotations_count": 2, "head_sha": "abc", "started_at": "s", "completed_at": "c", "html_url": "keep"}]},
            ),
            (
                "/repos/o/r/issues/1/timeline",
                [{"event": "labeled", "actor": {"login": "a"}, "created_at": "c", "label": {"name": "bug", "color": "drop"}, "assignee": {"login": "b"}, "commit_id": "abc", "source": {"drop": True}}],
                [{"event": "labeled", "actor": {"login": "a"}, "created_at": "c", "label": {"name": "bug"}, "assignee": {"login": "b"}, "commit_id": "abc"}],
            ),
        ]
        for endpoint, payload, expected in cases:
            with self.subTest(endpoint=endpoint):
                self.assertEqual(prune_response(payload, endpoint, "GET"), expected)

    def test_create_and_action_routes_use_their_own_outputs(self) -> None:
        self.assertEqual(
            prune_response(
                {"id": 1, "number": 7, "html_url": "keep", "state": "drop", "title": "drop"},
                "/repos/o/r/issues",
                "POST",
            ),
            {"id": 1, "number": 7, "html_url": "keep"},
        )
        self.assertEqual(
            prune_response(
                {"merged": True, "message": "Merged", "sha": "abc", "html_url": "drop"},
                "/repos/o/r/pulls/8/merge",
                "PUT",
            ),
            {"merged": True, "message": "Merged", "sha": "abc"},
        )
        self.assertEqual(
            prune_response(
                {"id": 77, "state": "APPROVED", "html_url": "keep", "body": "drop"},
                "/repos/o/r/pulls/8/reviews",
                "POST",
            ),
            {"id": 77, "state": "APPROVED", "html_url": "keep"},
        )
        self.assertEqual(
            prune_response(
                {"id": 89, "html_url": "keep", "body": "drop", "user": {"login": "drop"}},
                "/repos/o/r/issues/8/comments",
                "POST",
            ),
            {"id": 89, "html_url": "keep"},
        )

    def test_pull_request_routes_keep_head_and_base_sha(self) -> None:
        payload = {
            "number": 8,
            "title": "PR",
            "head": {"ref": "feature", "sha": "a" * 40, "label": "drop"},
            "base": {"ref": "main", "sha": "b" * 40, "label": "drop"},
            "node_id": "drop",
        }
        expected = {
            "number": 8,
            "title": "PR",
            "head": {"ref": "feature", "sha": "a" * 40},
            "base": {"ref": "main", "sha": "b" * 40},
        }
        self.assertEqual(prune_response(payload, "/repos/o/r/pulls/8", "GET"), expected)
        self.assertEqual(prune_response([payload], "/repos/o/r/pulls", "GET"), [expected])

    def test_method_mismatch_falls_back_to_noise_strip_not_the_route_schema(self) -> None:
        payload = {"message": "Validation Failed", "documentation_url": "https://docs.github.com", "errors": [{"field": "title"}]}

        result = prune_response(payload, "/repos/o/r/issues/1", "POST")

        self.assertEqual(result, payload)

    def test_error_details_without_method_keep_the_errors_array(self) -> None:
        payload = {"message": "Validation Failed", "documentation_url": "https://docs.github.com", "errors": [{"field": "title"}]}

        result = prune_response(payload, "/repos/o/r/issues/1")

        self.assertEqual(result, payload)

    def test_list_route_keeps_pull_request_marker(self) -> None:
        payload = [{"number": 2, "title": "t", "pull_request": {"html_url": "u"}, "node_id": "drop"}]

        result = prune_response(payload, "/repos/o/r/issues", "GET")

        self.assertEqual(result, [{"number": 2, "title": "t", "pull_request": {"html_url": "u"}}])

    def test_installation_repositories_route(self) -> None:
        payload = {"total_count": 1, "repositories": [{"full_name": "o/r", "id": 99, "node_id": "drop"}]}

        result = prune_response(payload, "/installation/repositories", "GET")

        self.assertEqual(result, {"repositories": [{"full_name": "o/r"}]})

    def test_large_list_is_cut_to_fit_context_budget_with_notice(self) -> None:
        payload = [{"id": index, "body": "x" * 1000} for index in range(100)]

        result = prune_response(payload, "/repos/o/r/issues/1/comments", "GET")

        self.assertIsInstance(result, list)
        self.assertLess(len(result), 101)
        self.assertIn("Truncated to", result[-1]["_notice"])
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))), 19_500)

    def test_large_object_truncates_long_text_but_preserves_structure(self) -> None:
        payload = {"title": "keep", "body": "x" * 30_000}

        result = prune_response(payload, "/repos/o/r/issues/1", "GET")

        self.assertEqual(result["title"], "keep")
        self.assertLess(len(result["body"]), 30_000)
        self.assertIn("_notice", result)
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))), 20_000)

    def test_large_nested_result_list_is_sliced_with_notice(self) -> None:
        payload = {
            "total_count": 100,
            "check_runs": [{"id": index, "output": {"summary": "x" * 1000}} for index in range(100)],
        }

        result = prune_response(payload, "/repos/o/r/commits/abc/check-runs", "GET")

        self.assertLess(len(result["check_runs"]), 100)
        self.assertIn("Truncated to", result["_notice"])
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))), 19_500)

    def test_percent_encoded_issue_route_still_uses_strict_allowlist(self) -> None:
        payload = {"number": 1, "user": {"login": "a", "node_id": "drop"}, "node_id": "drop"}

        result = prune_response(payload, "/repos/o/r/issues/%31", "GET")

        self.assertEqual(result, {"number": 1, "user": {"login": "a"}})

    def test_serialized_fallback_never_exceeds_budget_after_json_escaping(self) -> None:
        payload = {"outer": {f'key"\\{index}': [1] * 20 for index in range(2000)}}

        result = prune_response(payload, "/unusual")

        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))), 20_000)


if __name__ == "__main__":
    unittest.main()
