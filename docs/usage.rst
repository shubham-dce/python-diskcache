DiskCache CLI Usage
====================

:doc:`DiskCache <index>` ships a ``diskcache`` command line tool for
inspecting and manipulating a cache directory without writing any Python.
It's useful for quick lookups, scripting maintenance tasks (culling,
expiring, backing up), and poking around a cache while debugging.

.. contents::
   :depth: 2
   :local:

Installation & Invocation
--------------------------

Installing :doc:`DiskCache <index>` with `pip <https://pip.pypa.io/en/stable/>`_
also installs the ``diskcache`` console script::

    $ pip install --upgrade diskcache
    $ diskcache --version

If the console script isn't on your ``PATH``, the CLI can also be run as a
module::

    $ python -m diskcache.cli --version

Every command below assumes ``diskcache`` is on your ``PATH``; substitute
``python -m diskcache.cli`` if it isn't.

Global Options
---------------

These options are accepted before the subcommand name:

``-d DIR``, ``--directory DIR``
    Cache directory to operate on. Takes precedence over the
    ``DISKCACHE_DIRECTORY`` environment variable, which in turn takes
    precedence over the default, ``./cache`` (relative to the current
    working directory).

``-v``, ``--version``
    Print the installed :doc:`DiskCache <index>` version and exit.

::

    $ diskcache -d /var/cache/myapp keys
    $ DISKCACHE_DIRECTORY=/var/cache/myapp diskcache keys

Running ``diskcache`` with no subcommand prints help and exits with status 1.

Key-Value Commands
--------------------

get
...

Retrieve a value by key::

    $ diskcache set greeting "hello"
    $ diskcache get greeting
    hello

    $ diskcache get missing-key
    Error: key 'missing-key' not found

set
...

Set a value for a key, optionally with an expiration (seconds) and/or a tag::

    $ diskcache set session:42 "active" --expire 3600 --tag sessions

add
...

Like ``set``, but only stores the value if the key doesn't already exist (or
has expired)::

    $ diskcache add greeting "hi"
    Error: key 'greeting' already exists

delete
......

Remove a key::

    $ diskcache delete greeting
    $ diskcache delete greeting
    Error: key 'greeting' not found

touch
.....

Update a key's expiration time without changing its value::

    $ diskcache touch session:42 --expire 7200
    expire time updated for key: session:42

    $ diskcache touch missing-key --expire 60
    Error: key 'missing-key' not found or alread expired.

pop
...

Remove a key and print its value. ``--expire-time`` and/or ``--tag`` also
print that metadata alongside the value::

    $ diskcache pop session:42
    value: active

    $ diskcache pop session:42 --expire-time --tag
    value: active - expire_time: 1735689600.0 - tag: sessions

incr / decr
...........

Atomically increment or decrement an integer value. ``--delta`` sets the step
(default ``1``); ``--default`` sets the starting value if the key is missing
(default ``0``)::

    $ diskcache incr visits
    1
    $ diskcache incr visits --delta 5
    6
    $ diskcache decr visits --delta 2
    4

Inspecting the Cache
----------------------

count
.....

Print the number of items in the cache::

    $ diskcache count
    3

volume
......

Print the cache's on-disk size::

    $ diskcache volume
    36864 bytes (36.00 KB, 0.04 MB)

keys
....

List all keys, one per line. Filters combine with **AND** logic when more
than one is given:

``--tag TAG``
    Only show keys with this exact tag.

``--pattern GLOB``
    Only show keys whose name matches this glob pattern (``*``, ``?``), via
    Python's ``fnmatch``.

``--expired-only``
    Only show keys that have already expired but haven't been culled yet.

``--format {plain,json}``
    Output format; defaults to ``plain`` (one key per line). ``json`` prints
    a JSON array.

::

    $ diskcache keys
    session:42
    session:43
    user:1

    $ diskcache keys --pattern "session:*"
    session:42
    session:43

    $ diskcache keys --tag sessions --format json
    [
      "session:42",
      "session:43"
    ]

    $ diskcache keys --pattern "no-match:*"
    No keys found

.. note::
   Because ``keys`` filters by reading each key's metadata with the same
   lookup the ``get`` command uses, and that lookup treats already-expired
   keys as absent, ``--tag`` can never match a key that also matches
   ``--expired-only`` — an expired key's tag can no longer be read back.
   ``--pattern`` alone, and ``--expired-only`` alone, are unaffected by this.

stats
.....

Show cache hit/miss counters (only incremented while statistics are
enabled)::

    $ diskcache stats
    hits: 12 misses: 3

    $ diskcache stats --format json
    {
      "hits": 12,
      "misses": 3
    }

Maintenance Commands
----------------------

expire
......

Remove all items whose expiration time has passed::

    $ diskcache expire
    2 expired items removed from the cache.

cull
....

Remove items (oldest/least-used first, depending on eviction policy) until
the cache is back under its configured size limit::

    $ diskcache cull
    0 items culled from the cache.

clear
.....

Remove *every* item from the cache. This is destructive and prompts for
confirmation unless ``-y``/``--yes`` is given::

    $ diskcache clear
    This will remove all 3 items from the cache. Do you want to continue? [y/N]: y
    3 items cleared from the cache.

    $ diskcache clear --yes
    3 items cleared from the cache.

evict
.....

Remove all items with a given tag. Also destructive and prompts for
confirmation unless ``-y``/``--yes``::

    $ diskcache evict sessions --yes
    2 items evicted with tag sessions

check
.....

Verify database and filesystem consistency, optionally repairing problems
with ``--fix`` (which prompts for confirmation unless ``-y``/``--yes``, since
it can discard corrupted data)::

    $ diskcache check
    No warnings found. Database and filesystem are consistent.

    $ diskcache check --fix --yes
    This will resolve all the inconsistencies and warnings. Do you want to continue? [y/N]: y
    1 warnings found.

    <warning details...>

    $ diskcache check --format json
    {
      "consistent": true,
      "warnings": []
    }

Backup & Restore
-------------------

export
......

Back up the entire cache — keys, values, relative expiration, and tags — to
a portable pickle file::

    $ diskcache export backup.pkl
    3 item(s) exported to 'backup.pkl'

import
......

Restore items from a file previously written by ``export``. Existing keys
with the same name are overwritten, so this prompts for confirmation unless
``-y``/``--yes``::

    $ diskcache import backup.pkl
    This will overwrite existing cache data with matching keys. Continue? [y/N]: y
    3 item(s) imported from 'backup.pkl'

    $ diskcache import backup.pkl --yes
    3 item(s) imported from 'backup.pkl'

Interactive Shell
--------------------

``shell`` starts a REPL that reuses every command above without the
``diskcache`` prefix or re-resolving the cache directory on each call — handy
for a burst of exploration::

    $ diskcache shell
    diskcache interactive shell. Type 'exit' or 'quit' to leave.
    diskcache> set greeting hello
    diskcache> get greeting
    hello
    diskcache> keys
    greeting
    diskcache> exit

Type ``exit`` or ``quit``, or press ``Ctrl-D``, to leave the shell. Running
``shell`` from inside the shell itself is a no-op ("Already in the shell.").

Exit Codes
------------

Every ``diskcache`` subcommand returns ``0`` on success. A return of ``1``
indicates a handled failure — a missing key, a failed precondition (e.g.
``add`` on an existing key), an aborted confirmation prompt, a database
:class:`Timeout <diskcache.Timeout>`, or ``check`` reporting warnings. This
makes ``diskcache`` safe to use directly in shell scripts::

    $ diskcache get some-key > /dev/null || echo "key missing"
