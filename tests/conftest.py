"""Point JobScout at a throwaway data home before any of its modules are imported."""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

_HOME = Path(tempfile.mkdtemp(prefix="jobscout-test-"))
os.environ["JOBSCOUT_HOME"] = str(_HOME / "home")
os.environ["CLAUDE_CONFIG_DIR"] = str(_HOME / "claude")


@pytest.fixture(autouse=True)
def home():
    from jobscout import db, paths

    assert paths.DATA == _HOME / "home"
    shutil.rmtree(paths.DATA, ignore_errors=True)
    db.init()
    yield paths.DATA


def pytest_sessionfinish():
    shutil.rmtree(_HOME, ignore_errors=True)
