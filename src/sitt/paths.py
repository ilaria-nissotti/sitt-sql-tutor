"""Locations of the project folders, defined in one place.

    sitt-sql-tutor/
    ├── config/   models.toml (which LLMs can be used)
    ├── data/     Excel workbooks with tasks and database rows
    ├── output/   evaluation results
    └── .env      API keys (not in git)
"""

from pathlib import Path

#: Repository root (this file is src/sitt/paths.py).
PROJECT_ROOT = Path(__file__).resolve().parents[2]

CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "output"

MODELS_FILE = CONFIG_DIR / "models.toml"
ENV_FILE = PROJECT_ROOT / ".env"
