"""Entrypoint for the disconnected staging container. Only emit aggregate evidence."""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from scripts.rehearse_restore import rehearse


def run(source_kind, revision, stream, *, volume=Path("/source/calendar.db"),
        binaries=Path("/usr/lib/postgresql/17/bin")):
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Invalid candidate revision")
    with tempfile.TemporaryDirectory(prefix="staging-") as directory:
        if source_kind == "backup":
            source = Path(directory) / "backup.db"
            with source.open("xb") as dest:
                shutil.copyfileobj(stream, dest)
        elif source_kind == "volume":
            source = volume
            if source.is_symlink() or not source.is_file():
                raise ValueError("Expected a regular SQLite database")
        else:
            raise ValueError("Invalid source type")
        report = rehearse(source, binaries)
        report.update(candidate=revision, source_kind=source_kind, scope="docker_rehearsal")
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_kind", choices=("backup", "volume"))
    parser.add_argument("revision")
    args = parser.parse_args()
    try:
        if os.geteuid() == 0 or {p.name for p in Path("/sys/class/net").iterdir()} != {"lo"}:
            raise RuntimeError("Expected an isolated non-root container")
        if args.source_kind == "volume" and not (os.statvfs("/source").f_flag & os.ST_RDONLY):
            raise RuntimeError("Expected a read-only source")
        report = run(args.source_kind, args.revision, sys.stdin.buffer)
    except Exception as exc:
        # Exceptions can contain private data, paths, SQL parameters or DSNs.
        parser.exit(1, f"Staging rehearsal failed ({type(exc).__name__}). Check the SQLite copy, schema and disk space.\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
