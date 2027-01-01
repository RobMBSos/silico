"""One release identifier for Studio, the CLI, reports and downloads."""

import tomllib
from pathlib import Path

metadata = Path(__file__).resolve().parents[1] / "pyproject.toml"
if metadata.is_file() and metadata.parent.joinpath("harness/cli.py").is_file():
    VERSION = tomllib.loads(metadata.read_text())["project"]["version"]
else:
    from importlib.metadata import version

    VERSION = version("chip-harness")
