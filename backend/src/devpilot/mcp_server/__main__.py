import argparse
import asyncio
import sys

import uvicorn
from mcp.server.stdio import stdio_server

from devpilot.core.config import Settings, load_settings
from devpilot.core.logging import configure_logging
from devpilot.db.engine import create_engine
from devpilot.db.session import create_session_factory
from devpilot.github.client import GitHubClient
from devpilot.mcp_server.http import create_http_app
from devpilot.mcp_server.server import create_server
from devpilot.mcp_server.tools import Services


async def serve(settings: Settings, *, stdio: bool) -> None:
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    github = GitHubClient(settings.github_token)
    server = create_server(Services(sessions, github))
    try:
        if stdio:
            async with stdio_server() as (read, write):
                await server.run(read, write, server.create_initialization_options())
        else:
            assert settings.mcp_server_token is not None  # noqa: S101
            app = create_http_app(
                server, settings.mcp_server_token, sessions, host=settings.mcp_host
            )
            config = uvicorn.Config(
                app,
                host=settings.mcp_host,
                port=settings.mcp_port,
                log_config=None,
                access_log=False,
            )
            await uvicorn.Server(config).serve()
    finally:
        await github.aclose()
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="devpilot-mcp", description="DevPilot MCP server")
    parser.add_argument(
        "--stdio", action="store_true", help="serve over stdin/stdout instead of HTTP"
    )
    arguments = parser.parse_args()

    settings = load_settings()
    # over stdio, stdout carries the protocol
    configure_logging(
        settings.log_level, settings.log_format, sys.stderr if arguments.stdio else None
    )
    if not arguments.stdio and settings.mcp_server_token is None:
        sys.exit("MCP_SERVER_TOKEN must be set to serve over HTTP.")
    asyncio.run(serve(settings, stdio=arguments.stdio))


if __name__ == "__main__":
    main()
