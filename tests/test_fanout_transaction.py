"""Test diskcache.fanout_transaction.TransactionLog on its own, no shards
involved -- just checking the log does what it says on the tin."""

import shutil
import tempfile

import pytest

import diskcache as dc
from diskcache.fanout_transaction import TransactionLog, shards_for_keys


@pytest.fixture
def directory():
    path = tempfile.mkdtemp(prefix='diskcache-xtxn-')
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_begin_returns_growing_xids(directory):
    log = TransactionLog(directory)
    xid1 = log.begin([{'shard': 0}])
    xid2 = log.begin([{'shard': 1}])
    assert xid2 > xid1
    log.close()


def test_pending_reflects_applied_state(directory):
    log = TransactionLog(directory)
    xid = log.begin([{'shard': 0}, {'shard': 1}])

    [(pending_xid, entries, applied)] = list(log.pending())
    assert pending_xid == xid
    assert len(entries) == 2
    assert applied == [False, False]

    log.mark_applied(xid, 0)
    [(_, _, applied)] = list(log.pending())
    assert applied == [True, False]

    log.mark_applied(xid, 1)
    log.finish(xid)
    assert list(log.pending()) == []
    log.close()


def test_survives_reopen(directory):
    # The log must survive process restarts.
    log = TransactionLog(directory)
    xid = log.begin([{'shard': 0}])
    log.close()

    reopened = TransactionLog(directory)
    [(reopened_xid, entries, applied)] = list(reopened.pending())
    assert reopened_xid == xid
    assert applied == [False]
    reopened.close()

def test_shards_for_keys_sorted():
    cache = dc.FanoutCache(shards=8)
    try:
        keys = ['a', 'b', 'c', 'd', 'e']
        forward = shards_for_keys(cache, keys)
        backward = shards_for_keys(cache, list(reversed(keys)))
        assert forward == backward
        assert forward == sorted(forward)
    finally:
        cache.close()


def test_shards_for_keys_dedupes():
    cache = dc.FanoutCache(shards=4)
    try:
        # two keys landing on the same shard shouldn't produce a repeat
        # index, so find two keys that collide first
        by_shard = {}
        for i in range(200):
            index = cache._hash(i) % cache._count
            by_shard.setdefault(index, []).append(i)
        same_shard_pair = next(v for v in by_shard.values() if len(v) >= 2)[:2]

        indices = shards_for_keys(cache, same_shard_pair)
        assert len(indices) == len(set(indices))
    finally:
        cache.close()