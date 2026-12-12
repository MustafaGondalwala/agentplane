"""Tiny CLI with argparse."""

from __future__ import annotations

import argparse


class Greeter:
    """Says hello."""

    def greet(self, name: str) -> str:
        """Return a greeting."""
        return f"hello {name}"


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser."""
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("hello", help="say hello")
    sub.add_parser("bye", help="say bye")
    return p


def main() -> None:
    """Entry point."""
    build_parser().parse_args()


if __name__ == "__main__":
    main()
