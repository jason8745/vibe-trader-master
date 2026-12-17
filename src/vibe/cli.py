import argparse

from vibe import __version__


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="vibe-trader-master")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("mcp", help="run the MCP server on stdio")
    ui = sub.add_parser("ui", help="serve the dashboard for the research folder")
    ui.add_argument("--port", type=int, default=None)
    search = sub.add_parser("search", help="find a Taiwan stock or ETF")
    search.add_argument("query")

    args = parser.parse_args(argv)
    if args.cmd == "mcp":
        from vibe.mcp_server import main as serve

        serve()
    elif args.cmd == "ui":
        from vibe import viewer, workspace
        from vibe.mcp_server import VIEWER_PORT

        if msg := workspace.missing():
            raise SystemExit(msg)
        viewer.serve(workspace.path(), args.port or VIEWER_PORT)
    elif args.cmd == "search":
        from vibe.mcp_server import search_stock

        print(search_stock(args.query))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
