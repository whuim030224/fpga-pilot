"""Allow execution via `python -m fpga_pilot`."""

import sys

from fpga_pilot.cli import main

if __name__ == "__main__":
    sys.exit(main())
