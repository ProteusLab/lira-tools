"""Compatibility entry point for the MCP adapter in utils.mcp."""

from utils.mcp.server import main, make_server

__all__ = ["main", "make_server"]

if __name__ == "__main__":
    main()
