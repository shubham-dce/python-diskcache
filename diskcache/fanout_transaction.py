"""Store pending cross-shard transactions for recovery.

The log is kept separately from the cache shards so it can be used to
recover a transaction if the process crashes while committing.
"""

import json
import os.path as op
import sqlite3
import time
import base64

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


def _encode_value(value):
    # sqlite3.Binary/bytes need base64 to survive a json.dumps round trip
    if isinstance(value, (sqlite3.Binary, bytes, bytearray)):
        return {'b64': base64.b64encode(bytes(value)).decode('ascii')}
    return {'raw': value}


def _decode_value(encoded):
    if 'b64' in encoded:
        return sqlite3.Binary(base64.b64decode(encoded['b64']))
    return encoded['raw']


def _encode_set(index, db_key, raw, columns):
    expire_time, tag, size, mode, filename, db_value = columns
    return {
        'op': 'set',
        'shard': index,
        'key': _encode_value(db_key),
        'raw': raw,
        'expire_time': expire_time,
        'tag': tag,
        'size': size,
        'mode': mode,
        'filename': filename,
        'value': None if db_value is None else _encode_value(db_value),
    }


def _encode_delete(index, db_key, raw):
    return {
        'op': 'delete',
        'shard': index,
        'key': _encode_value(db_key),
        'raw': raw,
    }


def replay_entry(shard, entry):
    """Re-apply one journal entry to a shard during startup recovery.

    Set and delete operations are safe to replay after a crash.
    """
    db_key = _decode_value(entry['key'])
    raw = entry['raw']

    if entry['op'] == 'delete':
        rows = shard._sql(
            'SELECT rowid, filename FROM Cache WHERE key = ? AND raw = ?',
            (db_key, raw),
        ).fetchall()
        if rows:
            ((rowid, filename),) = rows
            if filename is not None:
                shard._disk.remove(filename)
            shard._sql('DELETE FROM Cache WHERE rowid = ?', (rowid,))
        return

    # entry['op'] == 'set'
    columns = (
        entry['expire_time'],
        entry['tag'],
        entry['size'],
        entry['mode'],
        entry['filename'],
        None if entry['value'] is None else _decode_value(entry['value']),
    )
    rows = shard._sql(
        'SELECT rowid FROM Cache WHERE key = ? AND raw = ?', (db_key, raw)
    ).fetchall()
    now = time.time()
    if rows:
        ((rowid,),) = rows
        shard._row_update(rowid, now, columns)
    else:
        shard._row_insert(db_key, raw, now, columns)


class CrossShardTransaction:
    """Transaction object used by FanoutCache.cross_transact().

    The cache creates this object after locking the required shards.
    """

    def __init__(self, fanout_cache, shards_by_index):
        self._cache = fanout_cache
        self._shards = shards_by_index  # {shard_index: Cache}
        self._journal = []  # redo entries, filled in as set()/delete() run

    def _shard_for(self, key):
        index = self._cache._hash(key) % self._cache._count
        try:
            shard = self._shards[index]
        except KeyError:
            raise KeyError(
                'key %r maps to shard %d, which cross_transact() did not'
                ' lock -- list every key you plan to touch when you open'
                ' the transaction' % (key, index)
            ) from None
        return index, shard

    def get(self, key, default=None):
        """Read `key`. Sees this transaction's own uncommitted writes."""
        _, shard = self._shard_for(key)
        return shard.get(key, default=default)

    def set(self, key, value, expire=None, tag=None):
        """Set `key` on its shard.

        Values are stored directly rather than read from a file-like object so
        the operation can be replayed during recovery.
        """
        index, shard = self._shard_for(key)
        now = time.time()
        db_key, raw = shard._disk.put(key)
        expire_time = None if expire is None else now + expire
        size, mode, filename, db_value = shard._disk.store(
            value, False, key=key
        )
        columns = (expire_time, tag, size, mode, filename, db_value)

        # update the shard directly so the caller's transaction stays open.
        rows = shard._sql(
            'SELECT rowid, filename FROM Cache WHERE key = ? AND raw = ?',
            (db_key, raw),
        ).fetchall()
        if rows:
            ((rowid, old_filename),) = rows
            if old_filename is not None:
                shard._disk.remove(old_filename)
            shard._row_update(rowid, now, columns)
        else:
            shard._row_insert(db_key, raw, now, columns)

        self._journal.append(_encode_set(index, db_key, raw, columns))

    def delete(self, key):
        """Delete `key` from its shard. Returns False if it wasn't there."""
        index, shard = self._shard_for(key)
        db_key, raw = shard._disk.put(key)
        rows = shard._sql(
            'SELECT rowid, filename FROM Cache WHERE key = ? AND raw = ?',
            (db_key, raw),
        ).fetchall()
        if not rows:
            return False
        ((rowid, filename),) = rows
        if filename is not None:
            shard._disk.remove(filename)
        shard._sql('DELETE FROM Cache WHERE rowid = ?', (rowid,))
        self._journal.append(_encode_delete(index, db_key, raw))
        return True