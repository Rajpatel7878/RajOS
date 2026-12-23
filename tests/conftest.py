"""Shared pytest setup: always use an isolated temporary SQLite database.

This runs before any test module imports the application, so the production
`rajos.db` is never opened or modified by the test suite.
"""

import os
import tempfile
from pathlib import Path

_TMP_DIR = tempfile.mkdtemp(prefix="rajos_tests_")
_DB_PATH = Path(_TMP_DIR) / "test_rajos.db"

# Force an isolated database even if backend/.env points at rajos.db.
os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
# Deterministic auth secret for tests.
os.environ["SECRET_KEY"] = "rajos-test-secret-key-not-for-production"
# Force the local LLM provider so tests never call a real provider by accident.
os.environ["DEFAULT_LLM_PROVIDER"] = "local"
os.environ["GEMINI_API_KEY"] = ""
os.environ["OPENAI_API_KEY"] = ""
# Keep the background daily digest disabled during tests.
os.environ["PHONE_DAILY_DIGEST_ENABLED"] = "false"


def pytest_sessionfinish(session, exitstatus):
    try:
        _DB_PATH.unlink(missing_ok=True)
        os.rmdir(_TMP_DIR)
    except Exception:
        pass
