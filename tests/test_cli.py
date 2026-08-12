
from diskcache.cli import resolve_directory, main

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