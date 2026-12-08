"""vidcut command line. Commands arrive once the architecture is agreed."""

import argparse

from vidcut import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vidcut", description=__doc__)
    parser.add_argument("--version", action="version", version=f"vidcut {__version__}")
    parser.parse_args(argv)
    parser.print_help()
    return 0
