"""Enable ``python -m kata_migration``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
