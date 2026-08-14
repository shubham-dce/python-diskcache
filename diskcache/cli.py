"""Command line interface to disk cache."""

import argparse
import fnmatch
import functools
import os
import sys
import pickle
import time
import shlex
import json

from diskcache import __version__
from diskcache.core import Cache, Timeout

# resolve cache directory
def resolve_directory(args):
    """Determines which cache directory to use.\n
    Precedence order: args.directory > env variable: DISKCACHE_DIRECTORY > default: './cache'
    """

    if args.directory is not None:
        return args.directory
    # if args does not contain directory, check env variable or use default directory as './cache' in the current folder
    return os.environ.get('DISKCACHE_DIRECTORY', './cache')

_MISSING = object() # sentinel for missing

def handle_timeout(action):
    """Decorator for cmd_* handlers: catch Timeout and print a consistent error message."""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(cache, args):
            try:
                return func(cache, args)
            except Timeout:
                key = getattr(args, 'key', None)
                if key is not None:
                    print(f"Error: Timeout Error occurred while {action} the value of '{key}'")
                else:
                    print(f"Error: Timeout Error occurred while {action}")
                return 1
        return wrapper
    return decorator

def cmd_get(cache, args):
    """Handle the 'get' subcommand: fetch and print a value by key."""
    value = cache.get(args.key, default=_MISSING) # keeping the _MISSING separate from the actual value 'None', original get method uses default=None for missing keys
    if value is _MISSING:
        print(f"Error: key '{args.key}' not found")
        return 1
    print(value)
    return 0

@handle_timeout('setting')
def cmd_set(cache, args):
    """Handle the 'set' subcommand: add the {key: value} pair to the cache"""
    cache.set(args.key, args.value, expire=args.expire, tag=args.tag)
    return 0

@handle_timeout('adding')
def cmd_add(cache, args):
    """Handle the 'add' subcommand: add the {key: value} pair only if the key does not already exist or has expired."""
    added = cache.add(args.key, args.value, expire=args.expire, tag=args.tag)
    if not added:
        print(f"Error: key '{args.key}' already exists")
        return 1

    return 0

@handle_timeout('deleting')
def cmd_delete(cache, args):
    """Handle the 'delete' subcommand: remove a key from the cache."""
    deleted = cache.delete(args.key)
    if not deleted:
        print(f"Error: key '{args.key}' not found")
        return 1

    return 0

@handle_timeout('touching')
def cmd_touch(cache, args):
    """Handle the 'touch' subcommand: update the expire time"""
    touched = cache.touch(args.key, expire=args.expire)
    if not touched:
        print(f"Error: key '{args.key}' not found or alread expired.")
        return 1

    if touched:
        print(f"expire time updated for key: {args.key}")
    return 0

@handle_timeout('popping')
def cmd_pop(cache, args):
    """Handle the 'pop' subcommand: remove corresponding item for key from the cache and returns value"""
    popped = cache.pop(args.key, default=_MISSING, expire_time=args.expire_time, tag=args.tag)

    value = popped[0] if args.expire_time or args.tag else popped

    if value is _MISSING:
        print(f"Error: key '{args.key}' not found")
        return 1

    if args.expire_time and args.tag:
        _, expire_time, tag = popped
        print(f"value: {value} - expire_time: {expire_time} - tag: {tag}")
    elif args.expire_time:
        _, expire_time = popped
        print(f"value: {value} - expire_time: {expire_time}")
    elif args.tag:
        _, tag = popped
        print(f"value: {value} - tag: {tag}")
    else:
        print(f"value: {value}")

    return 0

@handle_timeout('incrementing')
def cmd_incr(cache, args):
    increased = cache.incr(args.key, delta=args.delta, default=args.default)
    print(increased)
    return 0

@handle_timeout('decrementing')
def cmd_decr(cache, args):
    decreased = cache.decr(args.key, delta=args.delta, default=args.default)
    print(decreased)
    return 0

@handle_timeout('checking volume')
def cmd_volume(cache, args):
    """Handle the 'volume' subcommand: prints the total on-disk size of the cache"""
    total_size = cache.volume()
    print(f"{total_size} bytes ({total_size / 1024:.2f} KB, {total_size / (1024 ** 2):.2f} MB)")
    return 0

@handle_timeout('counting')
def cmd_count(cache, args):
    """Handle the 'count' subcommand: prints the number of items in the cache."""
    count = len(cache)
    print(count)
    return 0

@handle_timeout('listing keys') # cache.get() is involved, now and hence timeout handling is needed
def cmd_keys(cache, args):
    """Handle the 'keys' subcommand: list all the keys in the cache, optionally
    filtered by --tag, --pattern, and/or --expired-only (combined with AND)."""
    needs_metadata = args.tag is not None or args.expired_only
    not_found = True
    format_json = args.format == 'json'
    if format_json:
        matched_keys = []

    for key in cache.iterkeys():
        if args.pattern is not None and not fnmatch.fnmatch(str(key), args.pattern):
            continue

        if needs_metadata:
            # get() just won't find an already-expired key, even though iterkeys()
            # still lists it. That miss is our "expired" signal - and it also
            # means we can't get the tag back, so --tag never matches an expired key.
            value, _, tag = cache.get(key, default=_MISSING, expire_time=True, tag=True)
            is_expired = value is _MISSING

            if args.expired_only and not is_expired:
                continue

            if args.tag is not None and (is_expired or tag != args.tag):
                continue

        if format_json:
            matched_keys.append(key)

        not_found = False
        if not format_json:
            print(key)

    if format_json and not not_found:
        format_output(matched_keys, 'json')

    if not_found:
        if format_json:
            format_output([], 'json')
            return 1
        print("No keys found")
        return 1

    return 0

@handle_timeout('checking stats')
def cmd_stats(cache, args):
    """Handle the 'stats' subcommand: show cache hit/miss statistics."""
    hits, misses = cache.stats()
    if args.format == 'json':
        format_output({"hits": hits, "misses": misses}, 'json')
        return 0
    print(f"hits: {hits} misses: {misses}")
    return 0

@handle_timeout('clearing')
def cmd_clear(cache, args):
    """Handle the 'clear' subcommand: clears the entire cache and returns the number of items removed."""

    length = len(cache)
    prompt = f"This will remove all {length} items from the cache. Do you want to continue?"
    
    if not args.yes:
        confirmation = confirm(prompt=prompt)
        if not confirmation:
            print("Operation Aborted!")
            return 1

    cleared = cache.clear()
    print(f"{cleared} items cleared from the cache.")
    return 0

@handle_timeout('expiring')
def cmd_expire(cache, args):
    """Handle the 'expire' subcommand: removes expired items and returns the number of items removed."""
    expired = cache.expire()
    print(f"{expired} expired items removed from the cache.")
    return 0

@handle_timeout('culling')
def cmd_cull(cache, args):
    """Handle the 'cull' subcommand: culls items until volume is under the size limit and returns the number of items removed."""
    culled = cache.cull()
    print(f"{culled} items culled from the cache.")
    return 0

# explicit Timeout handling needed due to different shape
def cmd_evict(cache, args):
    "Handle the 'evict' subcommand: removes and returns the number of items removed with a specific tag from cache."

    prompt = f"This will remove all items tagged '{args.tag}'. Do you want to continue?"
    if not args.yes:
        confirmation = confirm(prompt)
        if not confirmation:
            print("Operation Aborted!")
            return 1

    try:
        evicted = cache.evict(args.tag)
    except Timeout as e:
        print(f"Error: Timeout occurred after evicting {e.args[0]} item(s) with tag '{args.tag}'")
        return 1

    print(f"{evicted} items evicted with tag {args.tag}")
    return 0

@handle_timeout('checking')
def cmd_check(cache, args):
    """Handle the 'check' subcommand: verify database and filesystem consistency."""
    
    if args.fix and not args.yes:
        prompt = "This will resolve all the inconsistencies and warnings. Do you want to continue?"
        confirmation = confirm(prompt)
        if not confirmation:
            print("Operation Aborted!")
            return 1
    
    checked = cache.check(fix=args.fix) # returns a list of warnings, if any.

    if(len(checked) == 0):
        if args.format == 'json':
            format_output({"consistent": True, "warnings": []}, 'json')
            return 0
        print("No warnings found. Database and filesystem are consistent.")
        return 0
    else:
        if args.format == 'json':
            format_output({"consistent": False, "warnings": checked}, 'json')
            return 1
        print(f"{len(checked)} warnings found.\n")
        for warning in checked:
            print(warning)
        return 1

def confirm(prompt):
    """Ask the user to confirm a destructive action. Returns ture only on an explicit yes."""
    response = input(f"{prompt} [y/N]: ").strip().lower()
    return response in ('y', 'yes')

@handle_timeout('exporting')
def cmd_export(cache, args):
    """Handle the 'export' subcommand: back up the cache contents to a portable file."""
    items = []
    for key in cache.iterkeys():
        value, expire_time, tag = cache.get(key, expire_time=True, tag=True)

        if expire_time is not None:
            expire = expire_time - time.time()
        else:
            expire = None

        items.append({
            'key' : key,
            'value' : value,
            'expire' : expire,
            'tag' : tag,
        })

    try:
        with open(args.file, 'wb') as f:
            pickle.dump(items, f)
    except OSError as e:
        print(f"Error: could not write to '{args.file}' : {e}")
        return 1

    print(f"{len(items)} item(s) exported to '{args.file}'")
    return 0

def cmd_import(cache, args):
    """Handle the 'import' subcommand: restore cache contents from a portable file."""
    try:
        with open(args.file, 'rb') as f:
            items = pickle.load(f)
    except OSError as e:
        print(f"Error: could not read '{args.file}': {e}")
        return 1
    except pickle.UnpicklingError as e:
        print(f"Error: '{args.file}' is not a valid export file: {e}")
        return 1

    if not args.yes:
        prompt = "This will overwrite existing cache data with matching keys. Continue?"
        if not confirm(prompt):
            print("Operation Aborted!")
            return 1

    imported = 0
    try:
        for item in items:
            cache.set(item['key'], item['value'], expire=item['expire'], tag=item['tag'])
            imported += 1
    except Timeout:
        print(f"Error: Timeout occurred after importing {imported} item(s)")
        return 1

    print(f"{imported} item(s) imported from '{args.file}'")
    return 0

def cmd_shell(cache, args):
    """Handle the 'shell' subcommand: interactive REPL reusing all existing commands"""

    parser, _ = build_parser()
    commands = get_commands()

    print("diskcache interactive shell. Type 'exit' or 'quit' to leave.")

    while True:
        try:
            line = input('diskcache> ')
        except (EOFError, KeyboardInterrupt):
            print()
            break

        line = line.strip()
        if not line:
            continue
        if line in ('exit', 'quit'):
            break

        tokens = shlex.split(line)

        try:
            shell_args = parser.parse_args(tokens)
        except SystemExit:
            continue

        if not shell_args.command:
            continue
        if shell_args.command == 'shell':
            print("Already in the shell.")
            continue

        handler = commands[shell_args.command]
        handler(cache, shell_args)

    return 0

def format_output(data, output_format):
    """Render output as json when requested."""
    if output_format == 'json':
        print(json.dumps(data, indent=2))
        return True
    return False

def build_parser():
    """Build the top level parser and its subparser.
    """
    parser = argparse.ArgumentParser(
        prog="diskcache",
        description="Command line interface for diskcache."
    )

    parser.add_argument(
        '-d', '--directory',
        default=None,
        help='cache directory (default: $DISKCACHE_DIRECTORY or ./cache)'
    )

    parser.add_argument(
        '-v', '--version',
        action='version',
        version=f" %(prog)s {__version__}"
    )

    subparsers = parser.add_subparsers(dest="command") # dest='command' will register the subcommand(get,set, etc.) in args.command

    #   subcommands parser
    get_parser = subparsers.add_parser('get', help='Retrieve a value by key')
    get_parser.add_argument('key', help='the key to look up')

    set_parser = subparsers.add_parser('set', help='Set a value for a key')
    set_parser.add_argument('key', help='the key name for key:value pair')
    set_parser.add_argument('value', help='the value for the key')
    # optional arguments
    set_parser.add_argument(
        '--expire',
        type=float,
        default=None,
        help='seconds until the key expires (default: no expiry)'
    )
    set_parser.add_argument(
        '--tag',
        default=None,
        help='tag to associate with the key'
    )

    add_parser = subparsers.add_parser('add', help='Add a value for a key only if it does not already exist')
    add_parser.add_argument('key', help='the key name for key:value pair')
    add_parser.add_argument('value', help='the value for the key')
    add_parser.add_argument(
        '--expire',
        type=float,
        default=None,
        help='seconds until the key expires (default: no expiry)'
    )
    add_parser.add_argument(
        '--tag',
        default=None,
        help='tag to associate with the key'
    )

    delete_parser = subparsers.add_parser('delete', help='Delete a key from the cache')
    delete_parser.add_argument('key', help='the key to delete')

    touch_parser = subparsers.add_parser('touch', help='Update the expire time of a key')
    touch_parser.add_argument('key', help='the key to touch')
    touch_parser.add_argument(
        '--expire',
        type=float,
        default=None,
        help='seconds until the key expires (default: no expiry)'
    )

    pop_parser = subparsers.add_parser('pop', help='Remove and return the value for a key')
    pop_parser.add_argument('key', help='the key to pop')
    pop_parser.add_argument(
        '--expire-time', # hyphen b/w expire and time converts to underscore by argparse
        action='store_true',  # if --expire-time flag is present in command then set the flag to true
        help='also print the expire time of the key'
    )
    pop_parser.add_argument(
        '--tag',
        action='store_true',   # if --tag flag is present in the command then set the flag to true
        help='also print the tag of the key'
    )

    incr_parser = subparsers.add_parser('incr', help='Increment the value of a key')
    incr_parser.add_argument('key', help='the key to increment')
    incr_parser.add_argument(
        '--delta',
        type=int,
        default=1,
        help='amount to increment by (default: 1)'
    )
    incr_parser.add_argument(
        '--default',
        type=int,
        default=0,
        help='value to use if the key is missing (default: 0)'
    )

    decr_parser = subparsers.add_parser('decr', help='Decrement the value of a key')
    decr_parser.add_argument('key', help='the key to decrement')
    decr_parser.add_argument(
        '--delta',
        type=int,
        default=1,
        help='amount to decrement by (default: 1)'
    )
    decr_parser.add_argument(
        '--default',
        type=int,
        default=0,
        help='value to use if the key is missing (default: 0)'
    )

    volume_parser = subparsers.add_parser('volume', help='Print the total size of the cache on disk')

    count_parser = subparsers.add_parser('count', help='Print the number of items in the cache')

    keys_parser = subparsers.add_parser('keys', help='Print all the keys in the cache')
    keys_parser.add_argument(
        '--tag',
        default=None,
        help='only show keys with this tag'
    )
    keys_parser.add_argument(
        '--pattern',
        default=None,
        help='only show keys matching this glob pattern (e.g. "user:*")'
    )
    keys_parser.add_argument(
        '--expired-only',
        action='store_true',
        help='only show keys that have already expired'
    )
    keys_parser.add_argument(
        '--format',
        choices=['plain', 'json'],
        default='plain',
        help='output format (default: plain)'
    )

    stats_parser = subparsers.add_parser('stats', help='Show cache hit/miss statistics')
    stats_parser.add_argument(
        '--format',
        choices=['plain', 'json'],
        default='plain',
        help='output format (default: plain)',
    )

    expire_parser = subparsers.add_parser('expire', help='Remove expired items from the cache')

    cull_parser = subparsers.add_parser('cull', help='Cull items from the cache until volume is under the size limit')

    clear_parser = subparsers.add_parser('clear', help='Remove all items from the cache')
    clear_parser.add_argument(
        '-y', '--yes',
        action='store_true',
        help='skip confirmation prompt'
    )

    evict_parser = subparsers.add_parser('evict', help='Remove items with a matching tag from the cache')
    evict_parser.add_argument('tag', help='the tag identifying items to evict')
    evict_parser.add_argument(
        '-y', '--yes',
        action='store_true',
        help='skip confirmation prompt'
    )

    check_parser = subparsers.add_parser('check', help='Verify database and filesystem consistency')
    check_parser.add_argument(
        '--fix',
        action='store_true',
        help='fix the inconsistencies found during checking'
    )
    check_parser.add_argument(
        '-y', '--yes',
        action='store_true',
        help='skip confirmation prompt'
    )
    check_parser.add_argument(
        '--format',
        choices=['plain', 'json'],
        default='plain',
        help='output format (default: plain)',
    )

    export_parser = subparsers.add_parser('export', help='Export the cache data to a portable file')
    export_parser.add_argument('file', help='File path to which data to be exported')

    import_parser = subparsers.add_parser('import', help='Import cache data from a portable file')
    import_parser.add_argument('file', help='File path from which data is to be imported')
    import_parser.add_argument(
        '-y', '--yes',
        action='store_true',
        help='skip confirmation prompt'
    )

    shell_parser = subparsers.add_parser('shell', help='Start an interactive shell for running commands')

    return parser, subparsers

def main(argv=None):
    """Entry point. argv=None lets the argparse read the sys.argv.\n
    Passing a list explicitly will enable testing.
    """
    parser, _ = build_parser()
    args = parser.parse_args(argv) 

    directory = resolve_directory(args)

    if not args.command:
        parser.print_help()
        return 1

    cache = Cache(directory)
    # commands dispatch
    commands = get_commands()

    handler = commands[args.command]
    return handler(cache, args)

def get_commands():
    return {
        'get' : cmd_get,
        'set' : cmd_set,
        'add' : cmd_add,
        'delete' : cmd_delete,
        'touch' : cmd_touch,
        'pop' : cmd_pop,
        'incr' : cmd_incr,
        'decr' : cmd_decr,
        'volume' : cmd_volume,
        'count' : cmd_count,
        'keys' : cmd_keys,
        'stats' : cmd_stats,
        'expire' : cmd_expire,
        'cull' : cmd_cull,
        'clear' : cmd_clear,
        'evict' : cmd_evict,
        'check' : cmd_check,
        'export' : cmd_export,
        'import' : cmd_import,
        'shell' : cmd_shell,
    }

if __name__ == '__main__':
    sys.exit(main())
