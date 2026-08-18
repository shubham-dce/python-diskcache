"""Test FanoutCache.rebalance under concurrent reads and writes."""

import shutil
import tempfile
import threading
import time

import pytest

import diskcache as dc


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