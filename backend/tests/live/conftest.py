"""Live tests call the real job APIs with the real transport and DNS. Opt in: JOBRADAR_LIVE=1."""
import os
from pathlib import Path

import pytest

HERE = Path(__file__).parent


def pytest_collection_modifyitems(items):
    for item in items:
        if HERE in item.path.parents:
            item.add_marker(pytest.mark.live)
            if os.environ.get("JOBRADAR_LIVE") != "1":
                item.add_marker(pytest.mark.skip(reason="live test: set JOBRADAR_LIVE=1"))
