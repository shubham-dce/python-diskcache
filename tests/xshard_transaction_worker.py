"""Worker script for cross_transact() crash tests.

Not a pytest file. launched with `python -m tests._xshard_transaction_worker`
by test_xshard_transaction_crash.py, and killed at a controlled point via the
XSHARD_KILL_AT env var.
"""

import os
import signal
import sys

import diskcache as dc

KILL_AT = os.environ['XSHARD_KILL_AT']
DIRECTORY = os.environ['XSHARD_DIRECTORY']


def die():
    # SIGKILL simulates an abrupt process termination rather than a clean exit.
    os.kill(os.getpid(), signal.SIGKILL)


def hook(name, *args):
    if name == KILL_AT:
        die()


def main():
    cache = dc.FanoutCache(DIRECTORY, shards=4)
    with cache.cross_transact(['a', 'b', 'c'], _debug_hook=hook) as xt:
        xt.set('a', 1)
        xt.set('b', 2)
        xt.set('c', 3)
    # Only reached when no kill point matched.
    cache.close()


if __name__ == '__main__':
    main()
    sys.exit(0)