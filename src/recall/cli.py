"""`recall` command line. Each subcommand is one small function; `main` dispatches."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence


def _trace(args: argparse.Namespace) -> int:
    from recall import trace

    rendered = trace.render_all()
    if args.check:
        problems = trace.diff(args.out, rendered)
        for p in problems:
            print(p, file=sys.stderr)
        if problems:
            print("viewer traces are out of date: run `make traces` and commit the result", file=sys.stderr)
            return 1
        print(f"{len(rendered)} trace files match")
        return 0
    for path in trace.write_all(args.out, rendered):
        print(path.name)
    return 0


def build_parser() -> argparse.ArgumentParser:
    from recall.trace import DEFAULT_OUT

    parser = argparse.ArgumentParser(prog="recall")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("trace", help="export the showcase REPLAY runs to viewer/traces/*.json")
    p.add_argument("--out", type=str, default=str(DEFAULT_OUT), help="output directory (default viewer/traces)")
    p.add_argument("--check", action="store_true", help="compare with --out instead of writing; exit 1 on drift")
    p.set_defaults(func=_trace)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
