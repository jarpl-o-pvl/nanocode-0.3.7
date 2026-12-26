"""NanoCode CLI entry point."""

from . import __version__


def main(argv=None):
    print(f"nanocode {__version__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
