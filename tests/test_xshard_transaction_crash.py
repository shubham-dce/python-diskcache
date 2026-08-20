"""Kill a real process at each stage of a cross_transact() commit and
check the cache recovers to a consistent state on the next open."""

import os
import shutil
import subprocess as sp
import sys
import tempfile

import pytest

import diskcache as dc

KILL_POINTS = [
    'before_log_write',
    'after_log_write',
    'after_shard_commit',   # fires after the FIRST shard commits
    'before_finish',        # all shards committed, log row not cleaned up
]


@pytest.fixture
def directory():
    path = tempfile.mkdtemp(prefix='diskcache-xtxn-crash-')
    yield path
    shutil.rmtree(path, ignore_errors=True)


def run_worker_and_kill(directory, kill_at):
    env = dict(os.environ, XSHARD_DIRECTORY=directory, XSHARD_KILL_AT=kill_at)
    proc = sp.Popen([sys.executable, '-m', 'tests._xshard_transaction_worker'], env=env)
    proc.wait(timeout=10)
    # SIGKILL exit code on POSIX is negative signal number
    assert proc.returncode != 0


@pytest.mark.parametrize('kill_at', KILL_POINTS)
def test_recover_after_kill(directory, kill_at):
    run_worker_and_kill(directory, kill_at)

    cache = dc.FanoutCache(directory, shards=4)
    try:
        if kill_at == 'before_log_write':
            # The log was not written, so the open shard transactions should
            # have been rolled back when the process died.
            assert 'a' not in cache
            assert 'b' not in cache
            assert 'c' not in cache
        else:
            # The log was written, so recovery should finish the transaction.
            assert cache['a'] == 1
            assert cache['b'] == 2
            assert cache['c'] == 3

        # either way, nothing should be left pending after reopening
        assert list(cache._xshard_log.pending()) == []
    finally:
        cache.close()

def test_recover_multiple_pending(directory):
    cache = dc.FanoutCache(directory, shards=4)
    entries_a = [{'op': 'set', 'shard': 0, 'key': {'raw': 'a'}, 'raw': True,
                  'expire_time': None, 'tag': None, 'size': 0, 'mode': 1,
                  'filename': None, 'value': {'raw': 1}}]
    entries_b = [{'op': 'set', 'shard': 1, 'key': {'raw': 'b'}, 'raw': True,
                  'expire_time': None, 'tag': None, 'size': 0, 'mode': 1,
                  'filename': None, 'value': {'raw': 2}}]
    cache._xshard_log.begin(entries_a)
    cache._xshard_log.begin(entries_b)
    cache.close()

    reopened = dc.FanoutCache(directory, shards=4)
    try:
        assert reopened.get('a') == 1
        assert reopened.get('b') == 2
        assert list(reopened._xshard_log.pending()) == []
    finally:
        reopened.close()