"""Test diskcache.fanout_transaction.TransactionLog on its own, no shards
involved -- just checking the log does what it says on the tin."""

import shutil
import tempfile

import pytest

from diskcache.fanout_transaction import TransactionLog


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