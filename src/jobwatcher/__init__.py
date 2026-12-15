"""jobwatcher: get an alert as soon as a company posts a new job."""

import sys


def main() -> None:
    from .cli import main as cli_main

    sys.exit(cli_main())
