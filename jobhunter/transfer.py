"""Move the personal data (CVs, jobs, statuses, people) to another computer, and back.

    python -m jobhunter.transfer export [--out FILE_OR_FOLDER]
    python -m jobhunter.transfer import FILE_OR_FOLDER

The export is a zip that is also a ready-to-run folder for a computer that only has Docker: a compose file
that pulls the published image, config.yaml, and the data (docs/SECOND_COMPUTER.md). API keys are never in it.
Importing REPLACES the job databases (nothing is merged) after backing up the current ones.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Iterator

from jobhunter import runlock
from jobhunter.config import ROOT

# file in the repo -> name in the bundle; for the other computer, never imported
KIT_FILES = {"config.yaml": "config.yaml", "docker-compose.portable.yml": "docker-compose.yml",
             "docs/SECOND_COMPUTER.md": "START_HERE.md"}


class TransferError(RuntimeError):
    pass


def is_personal(name: str) -> bool:
    """Whether a bundle path is personal data that travels. An allow-list: logs, locks, backups and
    key files stay behind, and a crafted zip cannot write anywhere else."""
    path = PurePosixPath(name)
    parts = path.parts
    if path.is_absolute() or ".." in parts or "\\" in name or ":" in name:
        return False
    if len(parts) > 2 and parts[0] == "users":
        parts = parts[2:]
        if parts == ("config.yaml",):
            return True
    return len(parts) > 1 and (parts[0] == "cv" or parts == ("data", "jobs.db")
                               or parts[:2] == ("data", "tailored"))


def _personal_files(root: Path) -> Iterator[tuple[str, Path]]:
    for top in ("cv", "data", "users"):
        for path in sorted((root / top).rglob("*")):
            name = path.relative_to(root).as_posix()
            if path.is_file() and is_personal(name):
                yield name, path


def _copy_db(source: str, target: Path, standalone: bool = False) -> None:
    """SQLite's own backup: consistent even while the dashboard has either file open."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source, uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if standalone:                     # one plain file, no -wal / -shm next to it
            dst.execute("PRAGMA journal_mode = DELETE")


def export_bundle(out: Path, root: Path = ROOT) -> Path:
    files = list(_personal_files(root))
    if not any(name.endswith("data/jobs.db") for name, _ in files):
        raise TransferError(f"no job database under {root}: nothing to export")
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.name + ".partial")
    try:
        with tempfile.TemporaryDirectory() as tmp, \
                zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as bundle:
            for source, name in KIT_FILES.items():
                if (root / source).exists():
                    bundle.write(root / source, name)
            for name, path in files:
                if path.name == "jobs.db":
                    copy = Path(tmp) / "jobs.db"
                    copy.unlink(missing_ok=True)
                    _copy_db(path.resolve().as_uri(), copy, standalone=True)
                    path = copy
                bundle.write(path, name)
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return out


def _unpack(bundle: Path, folder: Path) -> None:
    """The personal files of a zip, with their dates (the newest CV is the one in use)."""
    try:
        with zipfile.ZipFile(bundle) as z:
            for info in z.infolist():
                if info.is_dir() or not is_personal(info.filename):
                    continue
                target = folder / info.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(info))
                stamp = time.mktime((*info.date_time, 0, 0, -1))
                os.utime(target, (stamp, stamp))
    except (OSError, zipfile.BadZipFile) as e:
        raise TransferError(f"cannot read {bundle}: {e}") from e


def import_bundle(bundle: Path, root: Path = ROOT) -> list[str]:
    """Restore a zip, or the folder it was unzipped to. Returns the restored names."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = bundle
        if not bundle.is_dir():
            folder = Path(tmp)
            _unpack(bundle, folder)
        files = list(_personal_files(folder))
        if not any(name.endswith("data/jobs.db") for name, _ in files):
            raise TransferError(f"{bundle} is not a job-hunter export (no data/jobs.db in it)")
        restored = []
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for name, source in files:
            target = root / name
            if source.name == "jobs.db":
                if target.exists():
                    _copy_db(target.resolve().as_uri(),
                             target.parent / "backups" / f"jobs-before-import-{stamp}.db", standalone=True)
                # immutable: the bundle may sit on a read-only or Windows-mounted folder
                _copy_db(source.resolve().as_uri() + "?mode=ro&immutable=1", target)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                stat = source.stat()
                os.utime(target, (stat.st_atime, stat.st_mtime))
            restored.append(name)
    return restored


def _check_no_run() -> None:
    users = [p.name for p in (ROOT / "users").glob("*") if p.is_dir()]
    if any(runlock.running_pid(user) for user in ["", *users]):
        raise TransferError("a search is running: wait for it to finish or stop it first")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m jobhunter.transfer", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="pack the personal data into one zip")
    export.add_argument("--out", type=Path, default=ROOT / "data" / "transfer", help="zip file or folder")
    restore = commands.add_parser("import", help="replace the data here with an exported bundle")
    restore.add_argument("bundle", type=Path, help="the zip, or the folder it was unzipped to")
    args = parser.parse_args(argv)
    try:
        _check_no_run()
        if args.command == "export":
            out = args.out
            if out.suffix.lower() != ".zip":
                out = out / f"job-hunter-transfer-{datetime.now():%Y%m%d-%H%M%S}.zip"
            print(f"Exported to {export_bundle(out)}\nIt holds your CV and applications: keep it private. "
                  "API keys are not in it.")
        else:
            names = import_bundle(args.bundle)
            print(f"Imported {len(names)} files. A replaced database was first copied to data/backups/.")
    except (TransferError, OSError, sqlite3.Error) as e:
        print(f"transfer failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
