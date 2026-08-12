"""Command line interface to disk cache."""

import argparse
import os
import sys

from diskcache import __version__

# resolve cache directory
def resolve_directory(args):
    """Determines which cache directory to use.\n
    Precedence order: args.directory > env variable: DISKCACHE_DIRECTORY > default: './cache'
    """

    if args.directory is not None:
        return args.directory
    # if args does not contain directory, check env variable or use default directory as './cache' in the current folder
    return os.environ.get('DISKCACHE_DIRECTORY', './cache')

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

    return parser, subparsers

def main(argv=None):
    """Entry point. argv=None lets the argparse read the sys.argv.\n
    Passing a list explicitly will enable testing.
    """
    parser, subparsers = build_parser()
    args = parser.parse_args(argv) 

    directory = resolve_directory(args)

    if not args.command:
        parser.print_help()
        return 1

    return 0

if __name__ == '__main__':
    sys.exit(main())
