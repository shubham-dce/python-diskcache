"""Test concurrent cross-shard transactions."""

import multiprocessing as mp
import shutil
import tempfile
import threading

import pytest

import diskcache as dc


@pytest.fixture
def directory():
    path = tempfile.mkdtemp(prefix='diskcache-xtxn-conc-')
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_concurrent_threads_no_deadlock(directory):
    cache = dc.FanoutCache(directory, shards=4)
    keys = ['a', 'b', 'c', 'd']  # spread across shards
    errors = []

    def worker(order):
        try:
            with cache.cross_transact(order) as xt:
                for key in order:
                    xt.set(key, key)
        except Exception as exc:  # noqa: BLE001 want to see anything
            errors.append(exc)

    # Use opposite key orders to exercise the fixed shard lock order.
    t1 = threading.Thread(target=worker, args=(keys,))
    t2 = threading.Thread(target=worker, args=(list(reversed(keys)),))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert not t1.is_alive(), 'thread 1 did not finish. possible deadlock'
    assert not t2.is_alive(), 'thread 2 did not finish. possible deadlock'
    assert not errors, errors
    cache.close()


def _process_worker(directory, order, result_queue):
    cache = dc.FanoutCache(directory, shards=4)
    try:
        with cache.cross_transact(order) as xt:
            for key in order:
                xt.set(key, key)
        result_queue.put('ok')
    except Exception as exc:  # noqa: BLE001
        result_queue.put(repr(exc))
    finally:
        cache.close()


def test_concurrent_processes_no_deadlock(directory):
    cache = dc.FanoutCache(directory, shards=4)
    cache.close()
    keys = ['a', 'b', 'c', 'd']
    queue = mp.Queue()
    p1 = mp.Process(target=_process_worker, args=(directory, keys, queue))
    p2 = mp.Process(
        target=_process_worker, args=(directory, list(reversed(keys)), queue)
    )
    p1.start()
    p2.start()
    p1.join(timeout=15)
    p2.join(timeout=15)

    assert not p1.is_alive(), 'process 1 did not finish. possible deadlock'
    assert not p2.is_alive(), 'process 2 did not finish. possible deadlock'
    results = [queue.get(timeout=5) for _ in range(2)]
    assert results == ['ok', 'ok']


def test_single_shard_transaction(directory):
    cache = dc.FanoutCache(directory, shards=4)
    try:
        with cache.cross_transact(['same-key']) as xt:
            xt.set('same-key', 'v1')
            assert xt.get('same-key') == 'v1'
        assert cache['same-key'] == 'v1'
    finally:
        cache.close()


def test_multi_shard_all_or_nothing(directory):
    cache = dc.FanoutCache(directory, shards=8)
    try:
        keys = []
        shards = set()

        for i in range(100):
            key = 'k%d' % i
            shard = cache._hash(key) % cache._count
            if shard not in shards:
                shards.add(shard)
                keys.append(key)
            if len(shards) >= 2:
                break

        assert len(keys) >= 2

        with cache.cross_transact(keys) as xt:
            for i, key in enumerate(keys):
                xt.set(key, i)

        for i, key in enumerate(keys):
            assert cache[key] == i
    finally:
        cache.close()


def test_overlapping_keys_serialize(directory):
    cache = dc.FanoutCache(directory, shards=4)
    try:
        cache['shared'] = 0

        def bump(_):
            with cache.cross_transact(['shared', 'other']) as xt:
                current = xt.get('shared')
                xt.set('shared', current + 1)
                xt.set('other', current)

        threads = [threading.Thread(target=bump, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        # Each transaction must see the previous value of `shared`.
        assert cache['shared'] == 10
    finally:
        cache.close()