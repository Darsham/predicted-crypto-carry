"""Export the make.fun manifest without performing any network activity."""

import os
from pathlib import Path
import shutil
import sys


def export_manifest() -> int:
    """Place the repository manifest in the sandbox's output directory."""
    repository = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    destination_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    source = repository / "PREDICTED.json"
    destination = destination_dir / source.name

    try:
        destination_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    except OSError as error:
        print(f"Unable to export {source} to {destination}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(export_manifest())
