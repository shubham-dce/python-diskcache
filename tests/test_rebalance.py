"""Test FanoutCache.rebalance under concurrent reads and writes, and race conditions."""

import shutil
import tempfile
import threading
import time
from unittest import mock

import pytest

import diskcache as dc
from diskcache import fanout


@pytest.fixture
def directory():
    # separate fixture from test_fanout's, rebalance tests need to reopen
    # the same directory from more than one cache instance
    path = tempfile.mkdtemp(prefix='diskcache-rebalance-')
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_rebalance_grow(directory):
    cache = dc.FanoutCache(directory, shards=4)
    for num in range(200):
        cache[num] = num * num  # seed some data before rebalancing at all
    cache.rebalance(8, background=False)  # block so the test stays simple
    assert cache._count == 8
    for num in range(200):
        assert cache[num] == num * num  # nothing lost across the migration
    cache.close()


def test_rebalance_concurrent(directory):
    cache = dc.FanoutCache(directory, shards=4)
    for num in range(500):
        cache[num] = num
    stop = threading.Event()
    errors = []

    def hammer():
        # a busy background writer/reader running the whole time the
        # migration is copying data underneath it
        num = 500
        while not stop.is_set():
            try:
                cache[num] = num  # write a brand new key
                assert cache[num] == num  # and immediately read it back
                num += 1
            except Exception as error:  # pragma: no cover - failure path
                errors.append(error)

    workers = [threading.Thread(target=hammer) for _ in range(4)]
    for worker in workers:
        worker.start()

    cache.rebalance(12, background=True)
    cache.migrator.join(timeout=30)  # wait for the copy to actually finish
    time.sleep(1.2)  # let the post-cutover cleanup sleep elapse too

    stop.set()
    for worker in workers:
        worker.join()

    assert not errors  # nothing raised while shards were moving underneath
    for num in range(500):
        assert cache[num] == num  # original data survived the rebalance
    cache.close()


def test_rebalance_multi_process(directory):
    driver = dc.FanoutCache(directory, shards=4)
    driver[1] = 'a'
    follower = dc.FanoutCache(directory, shards=4)  # opens the same dir

    driver.rebalance(6, background=False)
    follower._route_interval = 0  # don't wait for the normal poll interval
    assert follower[1] == 'a'  # follower kept working during the migration
    assert follower._count == 6  # and picked up the cutover on its own

    driver.close()
    follower.close()


def test_rebalance_resume(directory):
    cache = dc.FanoutCache(directory, shards=4)
    for num in range(1000):
        cache[num] = num

    cache.rebalance(8, background=True)
    time.sleep(0.05)  # let the migrator start copying, then yank it away
    cache.migrator.stop()
    cache.migrator.join()

    status = cache.rebalance_status()
    assert status is not None  # migration is still marked in progress
    assert status['to_shards'] == 8

    # simulate a crash: throw away this instance without a clean close and
    # open a fresh one on the same directory, like a restarted process would
    cache._rebalance.close()
    resumed = dc.FanoutCache(directory, shards=4)
    resumed.rebalance(8, background=False)  # picks the checkpoint back up

    assert resumed.rebalance_status() is None  # finished, back to idle
    assert resumed._count == 8
    for num in range(1000):
        assert resumed[num] == num  # no data lost across the crash/resume
    resumed.close()


def test_rebalance_noop(directory):
    cache = dc.FanoutCache(directory, shards=4)
    cache.rebalance(4, background=False)  # already this size
    assert cache.rebalance_status() is None
    assert cache._count == 4
    cache.close()


def test_rebalance_conflict(directory):
    cache = dc.FanoutCache(directory, shards=4)
    cache.rebalance(8, background=True)
    with pytest.raises(ValueError):
        cache.rebalance(16, background=True)  # different target, not allowed
    cache.migrator.join(timeout=30)
    cache.close()


def pause_migrator_before_sync(cache, target_shards):
    # parks the migrator right after its main sweep and right before the
    # dirty-queue pass, so a test can inject a live write into that exact
    # window instead of hoping the OS scheduler lands it there
    reached = threading.Event()
    release = threading.Event()
    orig = fanout.ShardMigrator.sync_dirty

    def paused(self, old_shards, new_shards):
        reached.set()
        release.wait(timeout=10)
        return orig(self, old_shards, new_shards)

    patcher = mock.patch.object(fanout.ShardMigrator, 'sync_dirty', paused)
    patcher.start()
    cache.rebalance(target_shards, background=True)
    assert reached.wait(timeout=10), 'migrator never reached the sync pass'
    return patcher, release


def active_mirror(cache, key):
    # Force a route refresh here so the test sees the migration immediately.
    # Normal callers wait for the regular route refresh interval.
    cache._route_checked = 0.0
    _, mirror = cache._route(key)
    return mirror


def test_set_race_needs_dirty_queue(directory):
    cache = dc.FanoutCache(directory, shards=4)
    cache['k'] = 'v1'
    patcher, release = pause_migrator_before_sync(cache, 8)
    try:
        mirror = active_mirror(cache, 'k')
        assert mirror is not None, 'expected an active migration target'
        orig_set = mirror.set

        def broken_set(k, v, expire=None, read=False, tag=None, retry=False):
            raise dc.Timeout('forced')

        mirror.set = broken_set
        try:
            assert cache.set('k', 'v2') is True  # primary write still succeeds
        finally:
            mirror.set = orig_set
    finally:
        release.set()
        cache.migrator.join(timeout=10)
        patcher.stop()

    time.sleep(1.2)
    assert cache.get('k') == 'v2'  # would be 'v1' without the dirty queue
    cache.close()


def test_incr_race_needs_dirty_queue(directory):
    cache = dc.FanoutCache(directory, shards=4)
    cache['k'] = 10
    patcher, release = pause_migrator_before_sync(cache, 8)
    try:
        mirror = active_mirror(cache, 'k')
        assert mirror is not None
        orig_incr = mirror.incr

        def broken_incr(k, delta=1, default=0, retry=False):
            raise dc.Timeout('forced')

        mirror.incr = broken_incr
        try:
            assert cache.incr('k', 5) is not None
        finally:
            mirror.incr = orig_incr
    finally:
        release.set()
        cache.migrator.join(timeout=10)
        patcher.stop()

    time.sleep(1.2)
    assert cache.get('k') == 15  # would be 10, the delta silently dropped
    cache.close()


def test_delete_race_needs_dirty_queue(directory):
    cache = dc.FanoutCache(directory, shards=4)
    cache['k'] = 'gone-soon'
    patcher, release = pause_migrator_before_sync(cache, 8)
    try:
        mirror = active_mirror(cache, 'k')
        assert mirror is not None
        orig_delete = mirror.delete

        def broken_delete(k, retry=False):
            raise dc.Timeout('forced')

        mirror.delete = broken_delete
        try:
            assert cache.delete('k') is True
        finally:
            mirror.delete = orig_delete
    finally:
        release.set()
        cache.migrator.join(timeout=10)
        patcher.stop()

    time.sleep(1.2)
    assert cache.get('k') is None  # a resurrected key would fail this
    cache.close()


def test_migrator_thread_joins_cleanly(directory):
    # Thread already uses a private _stop() method. Using the same name for
    # the cancel event causes join() to fail when the thread finishes.
    # Exercise the full thread lifecycle here.
    cache = dc.FanoutCache(directory, shards=2)
    cache['k'] = 1
    cache.rebalance(4, background=True)
    cache.migrator.join(timeout=10)  # would raise here if the bug existed
    assert cache.migrator.is_alive() is False
    cache.close()


def test_concurrent_writers_no_index_error(directory):
    # self._count and self._shards used to be two separately-updated
    # attributes -- a reader could catch a fresh count paired with a
    # stale (shorter) shards tuple mid-cutover and throw IndexError
    driver = dc.FanoutCache(directory, shards=4)
    for i in range(200):
        driver[i] = i
    follower = dc.FanoutCache(directory, shards=4)
    follower._route_interval = 0.05

    errors = []
    stop = threading.Event()

    def hammer():
        num = 200
        while not stop.is_set():
            try:
                follower[num] = num
                assert follower[num] == num
                num += 1
            except Exception as error:  # pragma: no cover - failure path
                errors.append(error)

    workers = [threading.Thread(target=hammer) for _ in range(6)]
    for worker in workers:
        worker.start()

    driver.rebalance(9, background=True)
    driver.migrator.join(timeout=30)
    time.sleep(1.2)
    stop.set()
    for worker in workers:
        worker.join()

    assert not errors
    driver.close()
    follower.close()