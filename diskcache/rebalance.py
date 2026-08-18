"""Persistent state for FanoutCache shard rebalancing.

Stored in a separate sqlite file so processes can share the rebalancing
state without using the shard databases.
"""

import json
import os.path as op
import pickle
import sqlite3
import time
import shutil
import threading

from .core import ENOVAL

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

class ShardMigrator(threading.Thread):
    """Copy old shard data into the new generation.

    The cursor is checkpointed after each page so an interrupted migration
    can resume. Before cutover, retry keys whose mirror operation failed.
    """

    def __init__(self, cache, state, old_gen, old_count, new_gen, new_count, page_size=500):
        super().__init__(daemon=True)  # never block interpreter shutdown
        self._cache = cache  # FanoutCache, only used for _hash and paths
        self._state = state  # RebalanceState, the shared sqlite file
        self._old_gen = old_gen
        self._old_count = old_count
        self._new_gen = new_gen
        self._new_count = new_count
        self._page = page_size  # rows copied per round trip to sqlite, untuned
        self._cancel = threading.Event()

    def stop(self):
        # ask the loop to exit after finishing its current page
        self._cancel.set()

    def run(self):
        # open our own connections, separate from the live cache's, so a
        # slow migration never contends with normal get/set traffic
        old_shards = self._cache._open_shards(
            self._old_gen, self._old_count, self._cache._timeout,
            self._cache._disk, self._cache._settings,
        )
        new_shards = self._cache._open_shards(
            self._new_gen, self._new_count, self._cache._timeout,
            self._cache._disk, self._cache._settings,
        )
        try:
            cursor = self._state.read()['cursor']
            for index, shard in enumerate(old_shards):
                if self._cancel.is_set():
                    return  # crash/close requested, resume() picks this back up
                start = cursor.get(str(index), 0)  # rowid we left off at
                self.copy_shard(index, shard, new_shards, start)
            if self._cancel.is_set():
                return
            # Main copy is done. Sync keys whose live mirror update failed.
            # Keep this bounded so constant writes to the same key can't keep
            # migration open forever.
            self.sync_dirty(old_shards, new_shards)
            # all old shards are copied, so switch to the new generation
            self._state.finish(self._new_gen, self._new_count)
        finally:
            for shard in old_shards:
                shard.close()
            for shard in new_shards:
                shard.close()

        if self._cancel.is_set():
            return
        # Give other processes a moment to switch to the new generation
        # before removing the old shard directories.
        time.sleep(1.0)
        for num in range(self._old_count):
            path = self._cache._shard_directory(self._old_gen, num)
            shutil.rmtree(path, ignore_errors=True)

    def copy_shard(self, index, shard, new_shards, start):
        # walk the Cache table in rowid order, resumable from `start`
        last = start
        while not self._cancel.is_set():
            rows = shard._sql(
                'SELECT rowid, key, raw, expire_time, tag FROM Cache'
                ' WHERE rowid > ? ORDER BY rowid LIMIT ?',
                (last, self._page),
            ).fetchall()
            if not rows:
                break  # caught up to the end of this shard
            for rowid, db_key, raw, expire_time, tag in rows:
                key = shard._disk.get(db_key, raw)  # decode stored key back
                self.sync_one(key, shard, new_shards)
                last = rowid
            # Save the cursor after each page. After a crash we may copy this page
            # again, which is safe because set() replaces the existing value.
            cursor = self._state.read()['cursor']
            cursor[str(index)] = last
            self._state.save_cursor(cursor)

    def sync_one(self, key, old_shard, new_shards):
        """Make the new-generation copy of a key match the old shard."""
        result = old_shard.get(key, default=ENOVAL, expire_time=True, tag=True, retry=True)
        new_index = self._cache._hash(key) % self._new_count
        target = new_shards[new_index]
        if result[0] is ENOVAL:
            # key doesn't exist on old any more, make sure it's gone from
            # new too — otherwise a deleted key can resurrect at cutover
            target.pop(key, default=None)
            return
        value, expire_time, tag = result
        expire = None if expire_time is None else expire_time - time.time()
        if expire is not None and expire <= 0:
            target.pop(key, default=None)  # expired since, don't copy it
            return
        target.set(key, value, expire=expire, tag=tag, retry=True)

    def sync_dirty(self, old_shards, new_shards):
        # keep draining until a pass comes back empty, bounded so a key
        # that's being hammered by writes the whole time can't wedge the
        # migration open forever
        for _ in range(20):
            keys = self._state.drain_dirty()
            if not keys:
                return
            for key in keys:
                old_index = self._cache._hash(key) % self._old_count
                self.sync_one(key, old_shards[old_index], new_shards)