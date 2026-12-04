"""Source-layout launcher used by the README and Docker image."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from vox_sentinel.server import main


if __name__ == "__main__":
    main()
