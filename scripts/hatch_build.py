"""Use the same reviewed public files for Python builds and the standalone source ZIP."""

import runpy
import tempfile
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class PublicSources(BuildHookInterface):
    def initialize(self, version, build_data):
        # Editable installs point at the user's checkout. They distribute no source files.
        if version == "editable":
            return
        root = Path(self.root).resolve()
        source = runpy.run_path(str(root / "scripts/package-source.py"))
        source["checked_selection"](root)
        files = source["collect"](root)
        _, stamp = source["released"](files)
        source["scan"](files)
        self.stage = tempfile.TemporaryDirectory(prefix="silico-build-")
        target = Path(self.stage.name)
        # Hatchling also adds VCS ignore files, licences and build scripts by default.
        # Only the staged copies may ship. An extra default would bypass the review.
        include = build_data["force_include"] = {}
        if self.target_name == "wheel":
            # The wheel also needs a complete, writable project for tasks, experiments and examples.
            archive = target / "_source.zip"
            source["pack"](files, archive, stamp)
            source["verify"](archive)
            include[str(archive)] = "harness/_source.zip"
            names = [name for name in files if name.startswith("harness/") and name != "harness/__init__.py"]
        elif self.target_name == "sdist":
            files = source["inventoried"](files)
            names = [name for name in files if name != "pyproject.toml"]
        else:
            raise ValueError(f"No public file selection for {self.target_name}")
        for name in names:
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(files[name])
            if name.endswith((".sh", ".command")):
                path.chmod(0o755)
            include[str(path)] = name

    def finalize(self, version, build_data, artifact_path):
        if version != "editable":
            self.stage.cleanup()
