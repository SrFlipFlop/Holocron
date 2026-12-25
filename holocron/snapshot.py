"""Copy a Holocron library offline for backup or restore."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile


def snapshot(source, destination):
    with closing(sqlite3.connect(source.absolute().as_uri() + "?mode=ro", uri=True)) as reader:
        destination.mkdir(mode=0o700)
        with tempfile.TemporaryDirectory(dir=destination) as staging:
            copy = Path(staging) / "holocron.sqlite3"
            with closing(sqlite3.connect(copy)) as writer:
                reader.backup(writer)
                writer.execute("PRAGMA journal_mode=DELETE")
                tables = {name for name, in writer.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if not {"source_items", "source_versions", "jobs"} <= tables:
                    raise ValueError("Missing Holocron library tables")
                if writer.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise ValueError("Database integrity check failed")
                if writer.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("Broken database references")
            copy.chmod(0o600)
            (destination / copy.name).hardlink_to(copy)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    try:
        snapshot(args.database, args.new_directory)
    except FileExistsError:
        parser.exit(1, "Destination already exists. Choose a new directory.\n")
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"Snapshot failed: {error}\n")
