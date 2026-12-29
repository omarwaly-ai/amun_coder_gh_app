from __future__ import annotations

import unittest
from urllib.parse import parse_qs, urlsplit

from amun_coder_gh_app.client import GitHubError, UrllibClient
from https_server import LocalHTTPSServer


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = LocalHTTPSServer()
        cls.server.__enter__()
        cls.client = UrllibClient(cls.server.api_base, ssl_context=cls.server.client_context())

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)

    def setUp(self) -> None:
        self.server.requests.clear()

    def test_get_pagination_defaults_to_15_and_clamps_to_1_100(self) -> None:
        for supplied, expected in ((None, "15"), (500, "100"), (0, "1")):
            with self.subTest(supplied=supplied):
                params = {} if supplied is None else {"per_page": supplied}
                self.client.request("GET", "/repos/o/r/issues", params=params)
                query = parse_qs(urlsplit(self.server.requests[-1]["path"]).query)
                self.assertEqual(query["per_page"], [expected])

    def test_empty_204_is_success_with_empty_object(self) -> None:
        response = self.client.request("DELETE", "/empty")

        self.assertEqual(response.status, 204)
        self.assertEqual(response.data, {})

    def test_github_error_preserves_status_refusal_and_decoded_details(self) -> None:
        with self.assertRaises(GitHubError) as raised:
            self.client.request("GET", "/error")

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.message, "Resource not accessible by integration")
        self.assertEqual(raised.exception.details["documentation_url"], "https://docs.github.com")

    def test_redirect_is_not_followed(self) -> None:
        with self.assertRaises(GitHubError) as raised:
            self.client.request("GET", "/redirect", token="ghs_secret_token")

        self.assertEqual(raised.exception.status_code, 302)
        self.assertEqual(len(self.server.requests), 1)

    def test_actions_log_redirect_is_followed_without_credentials(self) -> None:
        response = self.client.request(
            "GET",
            "/repos/example/repo/actions/jobs/1/logs",
            token="ghs_secret_token",
        )

        self.assertEqual(response.status, 200)
        self.assertEqual(response.data, {"_raw": "step 1\nfailure: test did not pass\n"})
        self.assertEqual(len(self.server.requests), 2)
        download = self.server.requests[-1]
        self.assertEqual(download["path"], "/temporary-log-download")
        self.assertNotIn("Authorization", download["headers"])

    def test_rejects_absolute_urls_and_path_traversal(self) -> None:
        for endpoint in ("https://example.com/steal", "//example.com/steal", "/../app", "/%2e%2e/app"):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(GitHubError):
                    self.client.request("GET", endpoint)
        self.assertEqual(self.server.requests, [])

    def test_merge_sha_and_review_commit_id_pass_through_unchanged(self) -> None:
        merge = self.client.request("PUT", "/repos/o/r/pulls/1/merge", body={"sha": "abc123", "merge_method": "squash"})
        review = self.client.request("POST", "/repos/o/r/pulls/1/reviews", body={"commit_id": "def456", "event": "COMMENT"})

        self.assertEqual(merge.data["body"]["sha"], "abc123")
        self.assertEqual(review.data["body"]["commit_id"], "def456")

    def test_compare_and_dotted_paths_are_not_mistaken_for_traversal(self) -> None:
        for endpoint in ("/repos/o/r/compare/main...feature", "/repos/o/r/contents/file..txt"):
            with self.subTest(endpoint=endpoint):
                response = self.client.request("GET", endpoint)
                self.assertEqual(response.status, 200)

    def test_response_byte_limit_applies_to_success_and_error_bodies(self) -> None:
        limited = UrllibClient(
            self.server.api_base,
            ssl_context=self.server.client_context(),
            max_response_bytes=128,
        )
        for endpoint, status in (("/large", 200), ("/large-error", 422)):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(GitHubError) as raised:
                    limited.request("GET", endpoint)
                self.assertEqual(raised.exception.code, "response_too_large")
                self.assertEqual(raised.exception.status_code, status)


if __name__ == "__main__":
    unittest.main()
