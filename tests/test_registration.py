from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from amun_coder_gh_app import register
from amun_coder_gh_app.config import ConfigurationError


TOOL_NAMES = [
    "github_identity",
    "create_issue",
    "add_issue_comment",
    "list_issues",
    "issue_read",
    "create_pull_request_review",
    "merge_pull_request",
    "list_pull_requests",
    "pull_request_read",
    "create_pull_request",
]


class RecordingContext:
    def __init__(self) -> None:
        self.tools = []
        self.cli_commands = []
        self.hooks = []

    def register_tool(self, **kwargs) -> None:
        self.tools.append(kwargs)

    def register_cli_command(self, **kwargs) -> None:
        self.cli_commands.append(kwargs)

    def register_hook(self, *args) -> None:
        self.hooks.append(args)


class RegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        home = Path(self.tempdir.name)
        secrets = home / "secrets"
        secrets.mkdir()
        key = secrets / "app.pem"
        key.write_text("-----BEGIN PRIVATE KEY-----\ntest\n-----END PRIVATE KEY-----\n")
        self.home = home
        self.env = {
            "AMUN_CODER_GH_APP_CLIENT_ID": "Iv1.example",
            "AMUN_CODER_GH_APP_INSTALLATION_ID": "123",
            "AMUN_CODER_GH_APP_PRIVATE_KEY_PATH": "app.pem",
        }

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_unconfigured_plugin_still_registers_tools_and_operator_cli(self) -> None:
        # Tools register unconditionally; an unconfigured tool fails per call with
        # configuration_error, so fixing the config never requires a session restart.
        ctx = RecordingContext()

        register(ctx, env={}, home=self.home)

        self.assertEqual([tool["name"] for tool in ctx.tools], TOOL_NAMES)
        self.assertEqual([command["name"] for command in ctx.cli_commands], ["amun_coder_gh_app"])

    def test_configured_plugin_registers_the_ten_focused_tools(self) -> None:
        ctx = RecordingContext()

        register(ctx, env=self.env, home=self.home)

        self.assertEqual([tool["name"] for tool in ctx.tools], TOOL_NAMES)
        self.assertNotIn("github_app_api", [tool["name"] for tool in ctx.tools])
        self.assertEqual({tool["toolset"] for tool in ctx.tools}, {"amun_coder_gh_app"})
        for tool in ctx.tools:
            self.assertFalse(tool["schema"]["parameters"]["additionalProperties"])
            self.assertTrue(callable(tool["handler"]))
            properties = tool["schema"]["parameters"]["properties"]
            self.assertNotIn("endpoint", properties)
            self.assertNotIn("params", properties)
            self.assertNotIn("all_pages", properties)
        self.assertEqual([command["name"] for command in ctx.cli_commands], ["amun_coder_gh_app"])
        self.assertEqual(ctx.hooks, [])

    def test_tool_definitions_expose_only_the_reference_inputs(self) -> None:
        ctx = RecordingContext()
        register(ctx, env=self.env, home=self.home)
        tools = {tool["name"]: tool["schema"]["parameters"] for tool in ctx.tools}
        expected = {
            "github_identity": (set(), set()),
            "create_issue": ({"owner", "repo", "title", "body"}, {"owner", "repo", "title"}),
            "add_issue_comment": (
                {"owner", "repo", "issue_number", "body"},
                {"owner", "repo", "issue_number", "body"},
            ),
            "list_issues": (
                {"owner", "repo", "state", "labels", "sort", "direction", "since", "per_page", "page"},
                {"owner", "repo"},
            ),
            "issue_read": (
                {"method", "owner", "repo", "issue_number", "include_comments"},
                {"method", "owner", "repo", "issue_number"},
            ),
            "create_pull_request_review": (
                {"owner", "repo", "pull_number", "body", "event", "commit_id"},
                {"owner", "repo", "pull_number", "event"},
            ),
            "merge_pull_request": (
                {"owner", "repo", "pull_number", "commit_title", "commit_message", "merge_method", "sha"},
                {"owner", "repo", "pull_number"},
            ),
            "list_pull_requests": (
                {"owner", "repo", "state", "head", "base", "sort", "direction", "per_page", "page"},
                {"owner", "repo"},
            ),
            "pull_request_read": (
                {"method", "owner", "repo", "pull_number"},
                {"method", "owner", "repo", "pull_number"},
            ),
            "create_pull_request": (
                {"owner", "repo", "title", "body", "head", "base", "draft"},
                {"owner", "repo", "title", "head", "base"},
            ),
        }
        self.assertEqual(set(tools), set(expected))
        for name, (properties, required) in expected.items():
            with self.subTest(tool=name):
                self.assertEqual(set(tools[name]["properties"]), properties)
                self.assertEqual(set(tools[name]["required"]), required)
        self.assertEqual(tools["issue_read"]["properties"]["include_comments"]["type"], "boolean")
        for name in ("issue_read", "pull_request_read", "create_pull_request_review", "merge_pull_request", "add_issue_comment"):
            number_field = "issue_number" if name in {"issue_read", "add_issue_comment"} else "pull_number"
            self.assertEqual(tools[name]["properties"][number_field]["type"], "integer")
        for name in ("issue_read", "pull_request_read"):
            self.assertEqual(tools[name]["properties"]["method"]["enum"], ["get"])

    def test_each_tool_uses_its_own_handler_and_raw_api_is_removed(self) -> None:
        from amun_coder_gh_app import tools as tool_module

        ctx = RecordingContext()
        register(ctx, env=self.env, home=self.home)
        for tool in ctx.tools:
            with self.subTest(tool=tool["name"]):
                self.assertIs(tool["handler"], getattr(tool_module, tool["name"]))
        self.assertFalse(hasattr(tool_module, "github_app_api"))
        self.assertFalse(hasattr(tool_module, "GITHUB_APP_API_SCHEMA"))

    def test_partial_configuration_still_registers_everything(self) -> None:
        # Validation is per call; registration never depends on credential state.
        ctx = RecordingContext()

        register(ctx, env={"AMUN_CODER_GH_APP_CLIENT_ID": "123"}, home=self.home)

        self.assertEqual([tool["name"] for tool in ctx.tools], TOOL_NAMES)
        self.assertEqual([command["name"] for command in ctx.cli_commands], ["amun_coder_gh_app"])


if __name__ == "__main__":
    unittest.main()
