"""Entry point for the stdio MCP server.

The agent spawns this module as a child process, so Django is configured here
rather than on import. Run it from the repository root:

    .venv/bin/python -m mcp_server
"""

from __future__ import annotations

import os


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    import django

    django.setup()

    from .app import build_app

    build_app().run()


if __name__ == "__main__":
    main()
