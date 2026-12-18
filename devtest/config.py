"""Settings from devtest.toml, then devtest.local.toml (site-specific, not in git),
then the environment as DEVTEST_<NAME>; each later one wins."""

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILES = (ROOT / "devtest.toml", ROOT / "devtest.local.toml")


def load(files=CONFIG_FILES, environ=os.environ):
    settings = {}
    for path in files:
        if path.exists():
            settings.update(tomllib.loads(path.read_text()))
    for name, value in settings.items():
        override = environ.get(f"DEVTEST_{name.upper()}")
        if override is not None:
            settings[name] = type(value)(override)
    return settings
