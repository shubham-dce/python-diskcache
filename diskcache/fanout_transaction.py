"""Store pending cross-shard transactions for recovery.

The log is kept separately from the cache shards so it can be used to
recover a transaction if the process crashes while committing.
"""

import json
import os.path as op
import sqlite3
import time

from .core import Timeout

LOG_DBNAME = 'xshard-txn.db'


class TransactionLog:
    """Tiny sqlite-backed log of pending cross-shard commits."""

    def __init__(self, directory):
        self._path = op.join(directory, LOG_DBNAME)
        # use autocommit so each log update is durable independently
        self._con = sqlite3.connect(self._path, isolation_level=None)
        self._con.execute('PRAGMA journal_mode = wal')
        self._con.execute(
            'CREATE TABLE IF NOT EXISTS xshard_txn ('
            ' xid INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' payload TEXT NOT NULL,'   # json list of redo entries
            ' applied TEXT NOT NULL,'   # json list of bool, same length
            ' created REAL NOT NULL)'
        )

    def begin(self, entries):
        """Write the redo entries for a transaction that's about to commit.

        The log entry is used to recover the transaction if the process
        crashes during commit.
        """
        payload = json.dumps(entries)
        # one flag per redo entry records which shard commits survived a crash
        applied = json.dumps([False] * len(entries))
        cursor = self._con.execute(
            'INSERT INTO xshard_txn (payload, applied, created)'
            ' VALUES (?, ?, ?)',
            (payload, applied, time.time()),
        )
        return cursor.lastrowid

    def mark_applied(self, xid, position):
        """Flag one redo entry as landed, right after its shard commits."""
        row = self._con.execute(
            'SELECT applied FROM xshard_txn WHERE xid = ?', (xid,)
        ).fetchone()
        if row is None:
            # the transaction was already completed
            return
        applied = json.loads(row[0])
        applied[position] = True
        self._con.execute(
            'UPDATE xshard_txn SET applied = ? WHERE xid = ?',
            (json.dumps(applied), xid),
        )

    def finish(self, xid):
        """Drop the row -- every entry has landed, nothing left to recover."""
        self._con.execute('DELETE FROM xshard_txn WHERE xid = ?', (xid,))

    def pending(self):
        """Every transaction that didn't get a finish() call.

        Yields (xid, entries, applied) so the caller can work out which
        entries still need replaying.
        """
        rows = self._con.execute(
            'SELECT xid, payload, applied FROM xshard_txn'
        ).fetchall()
        for xid, payload, applied in rows:
            yield xid, json.loads(payload), json.loads(applied)

    def close(self):
        self._con.close()

def shards_for_keys(fanout_cache, keys):
    """Return shard indices for `keys` in ascending order.

    Sorting the indices gives all transactions the same lock order.
    """
    hash_ = fanout_cache._hash
    count = fanout_cache._count
    indices = {hash_(key) % count for key in keys}
    return sorted(indices)


def begin_shard(shard, retry):
    """Open a write transaction without committing it.

    Cross-shard transactions keep several shard transactions open so they
    can be committed in a fixed order.
    """
    sql = shard._sql
    while True:
        try:
            sql('BEGIN IMMEDIATE')
            return
        except sqlite3.OperationalError:
            if retry:
                continue
            raise Timeout from None


def commit_shard(shard):
    shard._sql('COMMIT')


def rollback_shard(shard):
    shard._sql('ROLLBACK')