from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

FIXTURE = Path(__file__).parent / "fixtures" / "sample_app"


@pytest.fixture(scope="session")
def payload():
    from codepath import scan_project

    return scan_project([str(FIXTURE)], profile="standard")


@pytest.fixture(scope="session")
def by_name(payload):
    return {f"{n['module']}.{n['qual']}": n for n in payload["nodes"]}
