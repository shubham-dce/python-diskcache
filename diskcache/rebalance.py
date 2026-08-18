"""Persistent state for FanoutCache shard rebalancing.

Stored in a separate sqlite file so processes can share the rebalancing
state without using the shard databases.
"""

import json
import os.path as op
import pickle
import sqlite3
import time


class RebalanceState:
    """Store the current shard layout and keys that need to be copied again."""

    def __init__(self, directory):
        # rebalance.db lives next to the numbered shard folders
        self._path = op.join(directory, 'rebalance.db')
        # Shared by the cache and migrator threads.
        # Each operation is committed immediately.
        self._con = sqlite3.connect(
            self._path, isolation_level=None, check_same_thread=False
        )
        # WAL lets readers continue while another connection is writing.
        self._con.execute('PRAGMA journal_mode = wal')
        self._con.execute(
            'CREATE TABLE IF NOT EXISTS state ('
            ' id INTEGER PRIMARY KEY CHECK (id = 0),'  # only ever one row
            ' status TEXT NOT NULL,'  # 'idle' or 'migrating'
            ' active_gen INTEGER NOT NULL,'  # generation currently live
            ' active_count INTEGER NOT NULL,'  # shard count currently live
            ' target_gen INTEGER,'  # generation being migrated to, or null
            ' target_count INTEGER,'  # shard count being migrated to
            ' cursor TEXT NOT NULL,'  # json {old_shard_index: last_rowid}
            ' updated REAL NOT NULL'  # time.time() of the last write
            ')'
        )
        # keys a mirror write/delete failed on, need a redo pass before
        # cutover so a dropped mirror op can't silently lose data
        self._con.execute(
            'CREATE TABLE IF NOT EXISTS dirty ('
            ' key_blob BLOB PRIMARY KEY'
            ')'
        )

    def init_if_missing(self, shard_count):
        # First process creates the row; later processes keep the existing state.
        self._con.execute(
            'INSERT OR IGNORE INTO state VALUES'
            ' (0, "idle", 0, ?, NULL, NULL, "{}", ?)',
            (shard_count, time.time()),
        )

    def read(self):
        # always row id 0, there is only ever one
        row = self._con.execute(
            'SELECT status, active_gen, active_count, target_gen,'
            ' target_count, cursor FROM state WHERE id = 0'
        ).fetchone()
        status, active_gen, active_count, target_gen, target_count, cursor = row
        return {
            'status': status,
            'active_gen': active_gen,
            'active_count': active_count,
            'target_gen': target_gen,
            'target_count': target_count,
            'cursor': json.loads(cursor),  # decode back into a real dict
        }

    def begin(self, active_gen, active_count, target_gen, target_count):
        # flips to migrating and records where we're headed, cursor resets
        # to empty since nothing has been copied to the new layout yet
        self._con.execute(
            'UPDATE state SET status = "migrating", active_gen = ?,'
            ' active_count = ?, target_gen = ?, target_count = ?,'
            ' cursor = "{}", updated = ? WHERE id = 0',
            (active_gen, active_count, target_gen, target_count, time.time()),
        )
        self._con.execute('DELETE FROM dirty')  # clear out any old leftovers

    def save_cursor(self, cursor):
        # called after every page copied, so keep this update tiny
        self._con.execute(
            'UPDATE state SET cursor = ?, updated = ? WHERE id = 0',
            (json.dumps(cursor), time.time()),
        )

    def finish(self, new_gen, new_count):
        # switch to the new generation and clear the migration state
        self._con.execute(
            'UPDATE state SET status = "idle", active_gen = ?,'
            ' active_count = ?, target_gen = NULL, target_count = NULL,'
            ' cursor = "{}", updated = ? WHERE id = 0',
            (new_gen, new_count, time.time()),
        )

    def mark_dirty(self, key):
        # Save failed mirror operations for the migrator to fix later.
        self._con.execute(
            'INSERT OR IGNORE INTO dirty VALUES (?)', (pickle.dumps(key),)
        )

    def drain_dirty(self):
        # Drain the current queue; the migrator repeats until it is empty.
        rows = self._con.execute('SELECT key_blob FROM dirty').fetchall()
        self._con.execute('DELETE FROM dirty')
        return [pickle.loads(blob) for (blob,) in rows]

    def close(self):
        self._con.close()  # drops our handle on rebalance.db