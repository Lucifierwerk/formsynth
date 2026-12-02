"""Server-side switch for local demonstration and end-to-end testing."""

import os


def test_mode_enabled() -> bool:
    return os.environ.get("FORMSYNTH_TEST_MODE") == "1"
