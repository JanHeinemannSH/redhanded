import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from redhanded import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli.main())
