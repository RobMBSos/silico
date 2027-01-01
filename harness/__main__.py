"""Run Studio or the CLI from a source archive using just Python."""

import sys

if sys.version_info < (3, 11):
    sys.exit("Silicø needs Python 3.11 or newer. Try python3.11 -m harness --help.")

from harness.cli import main

if __name__ == "__main__":
    main()
