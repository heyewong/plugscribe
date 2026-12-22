"""PyInstaller entry point for the bundled read-only MCP stdio server."""

from plugscribe.mcp_server import main


if __name__ == "__main__":
    raise SystemExit(main())
