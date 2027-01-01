"""Small, shareable description of the tools used to measure a design."""

import json
import re
import subprocess

from harness.version import VERSION

# A machine may also have private registry aliases for this same local image.
PUBLIC = r"hpretl/iic-osic-tools"
DIGEST = re.compile(PUBLIC + r"@sha256:[0-9a-f]{64}")
TAG = re.compile(PUBLIC + r":[a-zA-Z0-9_.-]+")
PLATFORM = re.compile(r"linux/[a-z0-9_]+(?:/v[0-9]+)?")


def describe(reference, platform=None, digests=None):
    """Include registry coordinates only for the public EDA image."""
    return dict(silico=VERSION, platform=platform if PLATFORM.fullmatch(platform or "") else None,
                image_tag=reference if TAG.fullmatch(reference or "") else None,
                image_digests=sorted(d for d in digests or () if DIGEST.fullmatch(d)))


def local(reference, identifier):
    """Read metadata once, at run time, from the pinned local image. No pull."""
    if re.fullmatch(r"sha256:[0-9a-f]{64}", identifier or ""):
        try:
            row = subprocess.run(
                ["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}} {{json .RepoDigests}}", identifier],
                capture_output=True, text=True, timeout=10, check=True,
            ).stdout.strip()
            platform, raw = row.split(" ", 1)
            return describe(reference, platform, json.loads(raw))
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            pass
    return describe(reference)


def instructions(info):
    lines = ["Silicø " + (info.get("silico") or "(version not recorded)"),
             "Image ID: " + (info.get("image_id") or "not recorded")]
    if tag := info.get("image_tag"):
        lines.append("Image tag at measurement: " + tag)
    if platform := info.get("platform"):
        lines.append("Tool platform: " + platform)
    if platform and info.get("image_digests"):
        digest = info["image_digests"][0]
        lines.extend(["To obtain this public image if missing, with network access:",
                      f"  docker pull --platform {platform} {digest}",
                      "  docker image inspect --format '{{.Id}}' " + digest,
                      "Check the local ID against the recorded ID above before running."])
    else:
        lines.append("Ask the source of the export for the matching tool image if it is missing.")
    return "\n".join(lines)


def comparison(folder):
    return f"""To compare a completed layout, from a matching Silicø source folder run:
  python3 -m harness verify-export /path/to/original.zip --rerun /path/to/{folder}
If installed as a command, use chip verify-export with the same arguments.
"""
