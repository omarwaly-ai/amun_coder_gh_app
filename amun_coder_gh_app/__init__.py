"""Amun Coder GitHub App plugin: ten focused tools and operator-only CLIs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .cli import main as cli_main
from .cli import register_cli
from .tools import TOOL_HANDLERS, TOOL_SPECS


def register(ctx: Any, *, env: Mapping[str, str] | None = None, home: Path | None = None) -> None:
    """Register the CLI and all ten tools unconditionally.

    Credentials are validated per tool call (each handler loads and checks the config when it
    runs), so enabling the plugin and fixing configuration never requires a session restart:
    an unconfigured tool returns a structured configuration_error, and the next call after
    fixing the config just works.
    """
    ctx.register_cli_command(
        name="amun_coder_gh_app",
        help="GitHub App diagnostics and Git operations",
        setup_fn=register_cli,
        handler_fn=cli_main,
        description="Operator-only GitHub App commands; never agent tools.",
    )

    for name, schema, emoji in TOOL_SPECS:
        ctx.register_tool(
            name=name,
            toolset="amun_coder_gh_app",
            schema=schema,
            handler=TOOL_HANDLERS[name],
            emoji=emoji,
        )


__all__ = ["register"]
