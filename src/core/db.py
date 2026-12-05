"""SQLite connection management with read-only and read-write support."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import sqlite3


class DatabaseManager:
    """Context-managed SQLite connection factory."""

    def __init__(self, db_path: Path, read_only: bool = False) -> None:
        """Initialize the manager for a target SQLite database file.

        Args:
            db_path: Path to the SQLite database file.
            read_only: If True, opens the database strictly in read-only URI mode.
        """
        self.db_path = Path(db_path)
        self.read_only = read_only

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured SQLite connection and manage transaction lifecycle."""
        if self.read_only:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        else:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.db_path)

        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        if not self.read_only:
            conn.execute("PRAGMA journal_mode = WAL;")

        try:
            yield conn
            if not self.read_only:
                conn.commit()
        except Exception:
            if not self.read_only:
                conn.rollback()
            raise
        finally:
            conn.close()
