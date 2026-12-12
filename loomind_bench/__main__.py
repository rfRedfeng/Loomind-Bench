"""Allow running `python3 -m loomind ...`."""
from loomind_bench.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
