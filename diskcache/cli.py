"""Command line interface to disk cache."""

import argparse
import functools
import os
import sys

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
                print(f"Error: Timeout Error occurred while {action} the value of '{args.key}'")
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
    commands = {
        'get' : cmd_get,
        'set' : cmd_set,
        'add' : cmd_add,
        'delete' : cmd_delete,
    }

    handler = commands[args.command]
    return handler(cache, args)

if __name__ == '__main__':
    sys.exit(main())
