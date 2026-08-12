import pytest
from diskcache.cli import (
    resolve_directory,
    main, 
    cmd_set, 
    cmd_get, 
    cmd_add, 
    cmd_delete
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
    return Cache(str(tmp_path))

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
    
    

