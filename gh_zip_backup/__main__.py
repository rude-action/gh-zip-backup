"""Allow `python -m gh_zip_backup`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
