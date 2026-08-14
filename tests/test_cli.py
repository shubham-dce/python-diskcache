import time
import pickle
import pytest
import json
from diskcache.cli import (
    resolve_directory,
    main,
    cmd_set,
    cmd_get,
    cmd_add,
    cmd_delete,
    cmd_touch,
    cmd_pop,
    cmd_incr,
    cmd_decr,
    cmd_volume,
    cmd_count,
    cmd_keys,
    cmd_stats,
    cmd_clear,
    cmd_expire,
    cmd_cull,
    cmd_evict,
    cmd_check,
    cmd_export,
    cmd_import,
    cmd_shell
)
from diskcache.core import Cache, Timeout

class FakeArgs:
    "fake args for resolve_directory."
    def __init__(self, directory=None):
        self.directory=directory

def test_resolve_directory_flag_takes_precedence(monkeypatch):
    monkeypatch.setenv('DISKCACHE_DIRECTORY', 'DISK_01')
    args = FakeArgs("DISK_02")
    assert resolve_directory(args) == 'DISK_02'

def test_resolve_directory_env_var_used_when_no_flag(monkeypatch):
    monkeypatch.setenv('DISKCACHE_DIRECTORY', 'DISK_01')
    args=FakeArgs()
    assert resolve_directory(args) == 'DISK_01'

def test_resolve_directory_default_when_nothing_set(monkeypatch):
    monkeypatch.delenv('DISKCACHE_DIRECTORY', raising=False)
    args=FakeArgs()
    assert resolve_directory(args) == './cache'

def test_main_no_command_prints_help_and_returns_1(capsys):
    result = main([])
    captured = capsys.readouterr()  # captures output from the stdout

    assert result == 1
    assert 'help' in captured.out

class FakeCoreArgs:
    """Fake class for mirroring arguments for the core commands methods"""
    def __init__(self, key=None, value=None, expire=None, tag=None):
        self.key = key
        self.value = value
        self.expire = expire
        self.tag = tag

@pytest.fixture
def cache(tmp_path):
    c = Cache(str(tmp_path))
    yield c
    c.close() 

def test_get_existing_key_returns_value(cache, capsys):
    cache.set("xen", 5)
    res = cmd_get(cache, FakeCoreArgs(key="xen"))
    captured = capsys.readouterr()

    assert res == 0
    assert "5" in captured.out # caputred.out is string

def test_get_missing_key_returns_error(cache, capsys):
    res = cmd_get(cache, FakeCoreArgs(key="xen"))
    captured = capsys.readouterr()

    assert res == 1
    assert "not found" in captured.out

def test_set_stores_value(cache, capsys):
    res = cmd_set(cache, FakeCoreArgs(key="xen", value=5))
    assert res == 0

    cmd_get(cache, FakeCoreArgs(key="xen"))
    captured = capsys.readouterr()

    assert "5" in captured.out

def test_set_timeout_returns_error(cache, monkeypatch, capsys):
    def fake_set_that_times_out(key, value, expire=None, tag=None):
        raise Timeout()

    monkeypatch.setattr(cache, 'set', fake_set_that_times_out) # replacing real cache.set method with fake method

    res = cmd_set(cache, FakeCoreArgs(key="xen", value=5))
    captured = capsys.readouterr()

    assert res == 1
    assert "Timeout Error" in captured.out

def test_add_new_key_succeeds(cache):
    res = cmd_add(cache, FakeCoreArgs(key="xen", value=5))
    assert res == 0

def test_add_existing_key_fails(cache, capsys):
    cache.set("xen", 5)
    res = cmd_add(cache, FakeCoreArgs(key="xen", value=5))
    captured = capsys.readouterr()
    assert res == 1
    assert "already exist" in captured.out

def test_delete_existing_key_succeeds(cache):
    cache.set("xen", 5)

    res = cmd_delete(cache, FakeCoreArgs(key="xen"))
    assert res == 0

def test_delete_missing_key_throws_error(cache, capsys):
    res = cmd_delete(cache, FakeCoreArgs(key="xen"))
    captured = capsys.readouterr()

    assert res == 1
    assert "not found" in captured.out

class FakeExtraArgs:
    """Fake class for mirroring arguments for the touch, pop, incr, decr, and keys commands.

    tag defaults to None, not False, to match how argparse actually
    leaves it when --tag isn't passed. cmd_keys checks `tag is not None`,
    so it needs a real None here. pop/evict only check truthiness, and
    None/False work the same for them either way.
    """
    def __init__(self, key=None, expire=None, expire_time=False, tag=None, delta=1, default=0, yes=False, pattern=None, expired_only=False, output_format=None):
        self.key = key
        self.expire = expire
        self.expire_time = expire_time
        self.tag = tag
        self.delta = delta
        self.default = default
        self.yes = yes
        self.pattern = pattern
        self.expired_only = expired_only
        self.format = output_format

def test_touch_updates_the_expire_time(cache, capsys):
    cache.set("xen", 10, 90)
    res = cmd_touch(cache, FakeExtraArgs(key="xen", expire=120))
    captured = capsys.readouterr()

    assert res == 0
    assert "updated" in captured.out

def test_touch_throws_error_on_missing_key(cache, capsys):
    res = cmd_touch(cache, FakeExtraArgs(key="xen", expire=120))
    captured = capsys.readouterr()

    assert res == 1
    assert "not found" in captured.out

def test_touch_timeout_returns_error(cache, monkeypatch, capsys):
    def fake_timeout_func(key, expire=None):
        raise Timeout()

    monkeypatch.setattr(cache, 'touch', fake_timeout_func)

    res = cmd_touch(cache, FakeExtraArgs(key="xen", expire=120))
    captured = capsys.readouterr()

    assert res == 1
    assert "Timeout Error" in captured.out

def test_pop_returns_value_and_remove_existing_key(cache, capsys):
    cache.set("xen", 12)
    res = cmd_pop(cache, FakeExtraArgs(key="xen"))
    captured = capsys.readouterr()

    assert res == 0
    assert "12" in captured.out

# verifying the key does not exists anymore in the cache
    status = cmd_get(cache, FakeCoreArgs(key="xen"))
    captured2 = capsys.readouterr()

    assert status == 1
    assert "not found" in captured2.out

def test_pop_returns_value_and_expire_time(cache, capsys):
    cache.set("xen", 12, expire=90)
    res = cmd_pop(cache, FakeExtraArgs(key="xen", expire_time=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "12" in captured.out
    assert "expire_time" in captured.out

def test_pop_returns_value_and_tag(cache, capsys):
    cache.set("xen", 12, tag="fruit")
    res = cmd_pop(cache, FakeExtraArgs(key="xen", tag=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "12" in captured.out
    assert "fruit" in captured.out

def test_pop_returns_value_expire_time_and_tag(cache, capsys):
    cache.set("xen", 12, expire=90, tag="fruit")
    res = cmd_pop(cache, FakeExtraArgs(key="xen", expire_time=True, tag=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "12" in captured.out
    assert "expire_time" in captured.out
    assert "fruit" in captured.out

def test_pop_throws_not_found_on_missing_key(cache, capsys):
    res = cmd_pop(cache, FakeExtraArgs(key="xen"))
    captured = capsys.readouterr()
    assert res == 1
    assert "not found" in captured.out

def test_incr_increments_value(cache, capsys):
    cache.set("xen", 5)
    res = cmd_incr(cache, FakeExtraArgs(key="xen"))
    captured = capsys.readouterr()

    assert res == 0
    assert "6" in captured.out

def test_incr_missing_key_uses_default(cache, capsys):
    res = cmd_incr(cache, FakeExtraArgs(key="xen", default=10))
    captured = capsys.readouterr()

    assert res == 0
    assert "11" in captured.out

def test_decr_decrements_value(cache, capsys):
    cache.set("xen", 5)
    res = cmd_decr(cache, FakeExtraArgs(key="xen"))
    captured = capsys.readouterr()

    assert res == 0
    assert "4" in captured.out

def test_decr_missing_key_uses_default(cache, capsys):
    res = cmd_decr(cache, FakeExtraArgs(key="xen", default=10))
    captured = capsys.readouterr()

    assert res == 0
    assert "9" in captured.out

def test_volume_prints_size_in_bytes_kb_and_mb(cache, capsys):
    res = cmd_volume(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "bytes" in captured.out
    assert "KB" in captured.out
    assert "MB" in captured.out

def test_count_prints_number_of_items(cache, capsys):
    cache.set("xen", 5)
    res = cmd_count(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "1" in captured.out

def test_keys_lists_all_keys(cache, capsys):
    cache.set("xen", 5)
    res = cmd_keys(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "xen" in captured.out

def test_keys_returns_error_when_empty(cache, capsys):
    res = cmd_keys(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 1
    assert "No keys found" in captured.out

def test_keys_filters_by_tag_matches(cache, capsys):
    cache.set("xen", 5, tag="fruit")
    cache.set("cola", 10, tag="drink")
    res = cmd_keys(cache, FakeExtraArgs(tag="fruit"))
    captured = capsys.readouterr()

    assert res == 0
    assert "xen" in captured.out
    assert "cola" not in captured.out

def test_keys_filters_by_tag_no_matches(cache, capsys):
    cache.set("xen", 5, tag="fruit")
    res = cmd_keys(cache, FakeExtraArgs(tag="drink"))
    captured = capsys.readouterr()

    assert res == 1
    assert "No keys found" in captured.out

def test_keys_filters_by_pattern_matches_some(cache, capsys):
    cache.set("user:1", "a")
    cache.set("user:2", "b")
    cache.set("order:1", "c")
    res = cmd_keys(cache, FakeExtraArgs(pattern="user:*"))
    captured = capsys.readouterr()

    assert res == 0
    assert "user:1" in captured.out
    assert "user:2" in captured.out
    assert "order:1" not in captured.out

def test_keys_filters_by_pattern_no_matches(cache, capsys):
    cache.set("xen", 5)
    res = cmd_keys(cache, FakeExtraArgs(pattern="nomatch*"))
    captured = capsys.readouterr()

    assert res == 1
    assert "No keys found" in captured.out

def test_keys_filters_by_expired_only_matches(cache, capsys, monkeypatch):
    cache.cull_limit = 0  # to prevent removal of already expired keys by the time set runs
    past = time.time() - 100
    monkeypatch.setattr(time, 'time', lambda: past)
    cache.set("xen", 5, expire=0.01)
    monkeypatch.undo()

    cache.set("cola", 10) 

    res = cmd_keys(cache, FakeExtraArgs(expired_only=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "xen" in captured.out
    assert "cola" not in captured.out

def test_keys_filters_by_expired_only_no_matches(cache, capsys):
    cache.set("xen", 5) 
    res = cmd_keys(cache, FakeExtraArgs(expired_only=True))
    captured = capsys.readouterr()

    assert res == 1
    assert "No keys found" in captured.out

def test_keys_combines_tag_and_pattern_with_and(cache, capsys):
    cache.set("user:1", "a", tag="fruit")  
    cache.set("user:2", "b", tag="drink")   
    cache.set("order:1", "c", tag="fruit")  
    res = cmd_keys(cache, FakeExtraArgs(tag="fruit", pattern="user:*"))
    captured = capsys.readouterr()

    assert res == 0
    assert "user:1" in captured.out
    assert "user:2" not in captured.out
    assert "order:1" not in captured.out

def test_keys_combines_pattern_and_expired_only_with_and(cache, capsys, monkeypatch):
    cache.cull_limit = 0  # to prevent removal of already expired keys by the time set runs
    past = time.time() - 100
    monkeypatch.setattr(time, 'time', lambda: past)
    cache.set("user:1", "a", expire=0.01)  
    cache.set("order:1", "b", expire=0.01)  
    monkeypatch.undo()

    cache.set("user:2", "c")  

    res = cmd_keys(cache, FakeExtraArgs(pattern="user:*", expired_only=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "user:1" in captured.out
    assert "user:2" not in captured.out
    assert "order:1" not in captured.out

def test_keys_tag_and_expired_only_can_never_both_match(cache, capsys, monkeypatch):
    past = time.time() - 100
    monkeypatch.setattr(time, 'time', lambda: past)
    cache.set("xen", 5, expire=0.01, tag="fruit")
    monkeypatch.undo()

    res = cmd_keys(cache, FakeExtraArgs(tag="fruit", expired_only=True))
    captured = capsys.readouterr()

    assert res == 1
    assert "No keys found" in captured.out

def test_keys_filters_return_not_found_on_empty_cache(cache, capsys):
    res = cmd_keys(cache, FakeExtraArgs(tag="fruit", pattern="*", expired_only=True))
    captured = capsys.readouterr()

    assert res == 1
    assert "No keys found" in captured.out

def test_keys_timeout_returns_error_when_filtering(cache, monkeypatch, capsys):
    cache.set("xen", 5, tag="fruit")

    def fake_get_that_times_out(key, default=None, expire_time=True, tag=True):
        raise Timeout()

    monkeypatch.setattr(cache, 'get', fake_get_that_times_out)

    res = cmd_keys(cache, FakeExtraArgs(tag="fruit"))
    captured = capsys.readouterr()

    assert res == 1
    assert "Timeout Error" in captured.out
    assert "listing keys" in captured.out

def test_stats_prints_hits_and_misses(cache, capsys):
    res = cmd_stats(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "hits" in captured.out
    assert "misses" in captured.out

def test_timeout_decorator_handles_missing_key_attribute(cache, monkeypatch, capsys):
    """Verify handle_timeout falls back gracefully for commands (volume/count/stats) whose args have no 'key'."""
    class NoKeyArgs:
        pass

    def fake_timeout_func():
        raise Timeout()

    monkeypatch.setattr(cache, 'volume', fake_timeout_func)

    res = cmd_volume(cache, NoKeyArgs())
    captured = capsys.readouterr()

    assert res == 1
    assert captured.out.strip() == "Error: Timeout Error occurred while checking volume"

# yes=True also covers the skip-prompt case: no input() is mocked here, so a
# stray prompt would raise OSError under captured output rather than silently pass
def test_clear_removes_all_items(cache, capsys):
    cache.set("xen", 5)
    cache.set("cola", 10)
    res = cmd_clear(cache, FakeExtraArgs(yes=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "2 items cleared" in captured.out
    assert len(cache) == 0

def test_expire_removes_expired_items(cache, capsys, monkeypatch):
    # fake "now" to be in the past while storing so a tiny positive expire is
    # already elapsed by the time cmd_expire runs with the real clock - avoids sleeping the test thread
    past = time.time() - 100
    monkeypatch.setattr(time, 'time', lambda: past)
    cache.set("xen", 5, expire=0.01)
    monkeypatch.undo()

    res = cmd_expire(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "1 expired items removed" in captured.out

def test_cull_removes_nothing_when_under_size_limit(cache, capsys):
    res = cmd_cull(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "0 items culled" in captured.out

def test_cull_removes_items_when_over_size_limit(cache, capsys):
    cache.set("xen", 5)
    cache.size_limit = 1  # volume() > size_limit so cull() has something to remove
    res = cmd_cull(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "1 items culled" in captured.out
    assert len(cache) == 0

# yes=True also covers the skip-prompt case: no input() is mocked here, so a
# stray prompt would raise OSError under captured output rather than silently pass
def test_evict_removes_items_with_matching_tag(cache, capsys):
    cache.set("xen", 5, tag="fruit")
    cache.set("cola", 10, tag="drink")
    res = cmd_evict(cache, FakeExtraArgs(tag="fruit", yes=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "1 items evicted" in captured.out
    assert len(cache) == 1

def test_evict_timeout_returns_error_with_partial_count(cache, monkeypatch, capsys):
    def fake_evict_that_times_out(tag):
        raise Timeout(3)  # Timeout's first arg carries the count evicted before it occurred

    monkeypatch.setattr(cache, 'evict', fake_evict_that_times_out)

    res = cmd_evict(cache, FakeExtraArgs(tag="fruit", yes=True))
    captured = capsys.readouterr()

    assert res == 1
    assert "Timeout occurred after evicting 3 item(s)" in captured.out
    assert "fruit" in captured.out

def test_evict_prompt_and_proceeds_on_yes(cache, monkeypatch, capsys):
    cache.set("xen", 5, tag="fruit")
    monkeypatch.setattr('builtins.input', lambda _: 'y')

    res = cmd_evict(cache, FakeExtraArgs(tag="fruit", yes=False))
    captured = capsys.readouterr()

    assert res == 0
    assert len(cache) == 0
    assert "items evicted" in captured.out

def test_evict_prompts_and_aborts_on_no(cache, monkeypatch, capsys):
    cache.set("xen", 5, tag="fruit")
    monkeypatch.setattr('builtins.input', lambda _: 'n')

    res = cmd_evict(cache, FakeExtraArgs(tag="fruit", yes=False))
    captured = capsys.readouterr()

    assert res == 1
    assert "Aborted" in captured.out
    assert len(cache) == 1  # nothing was actually evicted

class FakeCheckArgs:
    """Fake class for mirroring arguments for the check command"""
    def __init__(self, fix=False, yes=False, output_format=None):
        self.fix = fix
        self.yes = yes
        self.format = output_format

def test_check_reports_no_warnings(cache, capsys):
    cache.set("xen", 5)
    res = cmd_check(cache, FakeCheckArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "No warnings found" in captured.out

def test_check_reports_warnings(cache, monkeypatch, capsys):
    monkeypatch.setattr(cache, 'check', lambda fix=False: ["warning: bad row"])

    res = cmd_check(cache, FakeCheckArgs())
    captured = capsys.readouterr()

    assert res == 1
    assert "1 warnings found" in captured.out
    assert "warning: bad row" in captured.out

def test_check_skips_prompt_with_yes_flag(cache, capsys):
    res = cmd_check(cache, FakeCheckArgs(fix=True, yes=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "No warnings found" in captured.out

def test_check_prompt_and_proceeds_on_yes(cache, monkeypatch, capsys):
    monkeypatch.setattr('builtins.input', lambda _: 'y')

    res = cmd_check(cache, FakeCheckArgs(fix=True, yes=False))
    captured = capsys.readouterr()

    assert res == 0
    assert "No warnings found" in captured.out

def test_check_prompts_and_aborts_on_no(cache, monkeypatch, capsys):
    monkeypatch.setattr('builtins.input', lambda _: 'n')

    res = cmd_check(cache, FakeCheckArgs(fix=True, yes=False))
    captured = capsys.readouterr()

    assert res == 1
    assert "Aborted" in captured.out

def test_clear_prompt_and_proceeds_on_yes(cache, monkeypatch, capsys):
    cache.set("xen", 5)
    monkeypatch.setattr('builtins.input', lambda _: 'y')

    res = cmd_clear(cache, FakeExtraArgs(yes=False))
    captured = capsys.readouterr()

    assert res == 0
    assert "items cleared" in captured.out
    assert len(cache) == 0

def test_clear_prompts_and_aborts_on_no(cache, monkeypatch, capsys):
    cache.set("xen", 5)
    monkeypatch.setattr('builtins.input', lambda _: 'n')

    res = cmd_clear(cache, FakeExtraArgs(yes=False))
    captured = capsys.readouterr()

    assert res == 1
    assert "Aborted" in captured.out
    assert len(cache) == 1  # nothing was actually cleared

class FakeExportArgs:
    def __init__(self, file):
        self.file = file

def test_export_writes_all_items_to_file(cache, tmp_path, capsys):
    cache.set("xen", 5, tag="fruit")
    cache.set("cola", 10)

    export_path = tmp_path / "backup.pkl"
    res = cmd_export(cache, FakeExportArgs(file=str(export_path)))
    captured = capsys.readouterr()

    assert res == 0
    assert "2 item(s) exported" in captured.out

    with open(export_path, 'rb') as f:
        items = pickle.load(f)

    assert len(items) == 2
    xen_item = next(item for item in items if item['key'] == 'xen')
    assert xen_item['value'] == 5
    assert xen_item['tag'] == 'fruit'
    assert xen_item['expire'] is None

def test_export_fails_gracefully_on_invalid_path(cache, tmp_path, capsys):
    cache.set("xen", 5)

    bad_path = tmp_path / "nonexistent-dir" / "backup.pkl"
    res = cmd_export(cache, FakeExportArgs(file=str(bad_path)))
    captured = capsys.readouterr()

    assert res == 1
    assert "Error" in captured.out

class FakeImportArgs:
    """Fake class for mirroring arguments fot the import command"""
    def __init__(self, file=None, yes=False):
        self.file = file
        self.yes = yes

# also checks that -y/--yes flag skips the prompt
def test_import_restores_all_items(cache, tmp_path, capsys):
    export_path = tmp_path / "backup.pkl"
    items = [
        {'key': 'xen', 'value': 5, 'expire': None, 'tag': 'fruit'},
        {'key': 'cola', 'value': 10, 'expire': None, 'tag': None},
    ]
    with open(export_path, 'wb') as f:
        pickle.dump(items, f)

    res = cmd_import(cache, FakeImportArgs(file=str(export_path), yes=True))
    captured = capsys.readouterr()

    assert res == 0
    assert "2 item(s) imported" in captured.out
    assert cache.get('xen') == 5
    assert cache.get('cola') == 10

def test_import_prompts_and_proceeds_on_yes(cache, tmp_path, monkeypatch):
    export_path = tmp_path / "backup.pkl"
    items = [{'key': 'xen', 'value': 5, 'expire': None, 'tag': None}]
    with open(export_path, 'wb') as f:
        pickle.dump(items, f)

    monkeypatch.setattr('builtins.input', lambda _: 'y')

    res = cmd_import(cache, FakeImportArgs(file=str(export_path), yes=False))

    assert res == 0
    assert cache.get('xen') == 5

def test_import_prompts_and_aborts_on_no(cache, tmp_path, monkeypatch, capsys):
    export_path = tmp_path / "backup.pkl"
    items = [{'key': 'xen', 'value': 5, 'expire': None, 'tag': None}]
    with open(export_path, 'wb') as f:
        pickle.dump(items, f)
    monkeypatch.setattr('builtins.input', lambda _: 'n')

    res = cmd_import(cache, FakeImportArgs(file=str(export_path), yes=False))
    captured = capsys.readouterr()

    assert res == 1
    assert "Aborted" in captured.out

def test_import_fails_gracefully_on_missing_file(cache, tmp_path, capsys):
    missing_path = tmp_path / "does-not-exist.pkl"
    res = cmd_import(cache, FakeImportArgs(file=str(missing_path), yes=True))
    captured = capsys.readouterr()

    assert res == 1
    assert "Error" in captured.out

def test_import_fails_gracefully_on_corrupted_file(cache, tmp_path, capsys):
    bad_path = tmp_path / "not-a-pickle.pkl"
    with open(bad_path, 'wb') as f:
        f.write(b"this is definitely not valid pickle data \x00\x01\x02")

    res = cmd_import(cache, FakeImportArgs(file=str(bad_path), yes=True))
    captured = capsys.readouterr()

    assert res == 1
    assert "Error" in captured.out

def test_import_reports_partial_count_on_timeout(cache, tmp_path, monkeypatch, capsys):
    export_path = tmp_path / "backup.pkl"
    items = [
        {'key': 'xen', 'value': 5, 'expire': None, 'tag': None},
        {'key': 'cola', 'value': 10, 'expire': None, 'tag': None},
        {'key': 'soap', 'value': 20, 'expire': None, 'tag': None},
    ]
    with open(export_path, 'wb') as f:
        pickle.dump(items, f)

    call_count = [0]

    def fake_set_that_fails_on_second_call(key, value, expire=None, tag=None):
        call_count[0] += 1
        if call_count[0] == 2:
            raise Timeout()

    monkeypatch.setattr(cache, 'set', fake_set_that_fails_on_second_call)

    res = cmd_import(cache, FakeImportArgs(file=str(export_path), yes=True))
    captured = capsys.readouterr()

    assert res == 1
    assert "1" in captured.out

def test_shell_processes_commands_and_exits(cache, monkeypatch, capsys):
    responses = iter(['set foo bar', 'get foo', 'exit'])
    monkeypatch.setattr('builtins.input', lambda _: next(responses))

    res = cmd_shell(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "bar" in captured.out
    assert cache.get('foo') == 'bar'

def test_shell_survives_invalid_command(cache, monkeypatch, capsys):
    responses = iter(['bogus-command', 'get foo', 'exit'])
    monkeypatch.setattr('builtins.input', lambda _: next(responses))
    cache.set('foo', 'bar')

    res = cmd_shell(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0
    assert "bar" in captured.out

def test_shell_exits_on_eof(cache, monkeypatch, capsys):
    def raise_eof(_):
        raise EOFError()

    monkeypatch.setattr('builtins.input', raise_eof)

    res = cmd_shell(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0

def test_shell_skips_empty_input(cache, monkeypatch, capsys):
    responses = iter(['', 'exit'])
    monkeypatch.setattr('builtins.input', lambda _: next(responses))

    res = cmd_shell(cache, FakeExtraArgs())
    captured = capsys.readouterr()

    assert res == 0

def test_keys_json_format_returns_matched_keys(cache, capsys):
    cache.set("xen", 5)
    cache.set("cola", 10)

    res = cmd_keys(cache, FakeExtraArgs(output_format='json'))
    captured = capsys.readouterr()

    assert res == 0
    result = json.loads(captured.out)
    assert sorted(result) == ["cola", "xen"]

def test_keys_json_format_returns_empty_array_when_no_matches(cache, capsys):
    res = cmd_keys(cache, FakeExtraArgs(output_format='json'))
    captured = capsys.readouterr()

    assert res == 1
    result = json.loads(captured.out)
    assert result == []

def test_stats_json_format_returns_hits_and_misses(cache, capsys):
    res = cmd_stats(cache, FakeExtraArgs(output_format='json'))
    captured = capsys.readouterr()

    assert res == 0
    result = json.loads(captured.out)
    assert result == {"hits": 0, "misses": 0}

def test_check_json_format_reports_no_warnings(cache, capsys):
    cache.set("xen", 5)
    res = cmd_check(cache, FakeCheckArgs(output_format='json'))
    captured = capsys.readouterr()

    assert res == 0
    result = json.loads(captured.out)
    assert result == {"consistent": True, "warnings": []}

def test_check_json_format_reports_warnings(cache, monkeypatch, capsys):
    monkeypatch.setattr(cache, 'check', lambda fix=False: ["warning: bad row"])

    res = cmd_check(cache, FakeCheckArgs(output_format='json'))
    captured = capsys.readouterr()

    assert res == 1
    result = json.loads(captured.out)
    assert result == {"consistent": False, "warnings": ["warning: bad row"]}