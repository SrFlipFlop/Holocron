"""SQLite connections with explicit transaction and connection lifetimes."""
import sqlite3
from collections import OrderedDict
from pathlib import Path
import threading
from .schema import initialize_connection


class Connection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def connect(database):
    connection = sqlite3.connect(database, timeout=10, factory=Connection)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = NORMAL")
    except Exception:
        connection.close()
        raise
    return connection


# Serialize schema upgrades in this process. Cache only successful upgrades, and
# verify both file identity and SQLite schema version so replacement is safe.

_initialize_lock = threading.Lock()
_initialized = OrderedDict()


def initialize(database):
    database = Path(database).resolve()
    database.parent.mkdir(parents=True, exist_ok=True)
    with _initialize_lock:
        with connect(database) as connection:
            stat = database.stat()
            version = connection.execute('PRAGMA schema_version').fetchone()[0]
            identity = (stat.st_dev, stat.st_ino, version)
            if _initialized.get(database) == identity:
                _initialized.move_to_end(database)
                return
            initialize_connection(connection)
            version = connection.execute('PRAGMA schema_version').fetchone()[0]
            stat = database.stat()
        _initialized[database] = (stat.st_dev, stat.st_ino, version)
        _initialized.move_to_end(database)
        while len(_initialized) > 128:
            _initialized.popitem(last=False)
