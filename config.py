"""Central settings. Change values here instead of hunting through the code."""

from pathlib import Path

BASE_DIR = Path(__file__).parent

# --- Files ---
SAMPLES_DIR = BASE_DIR / "samples"    # made-up data, committed to git
DATA_DIR = BASE_DIR / "data"          # your own files, git-ignored
SUPPORTED_EXTENSIONS = {".csv", ".xlsx"}
