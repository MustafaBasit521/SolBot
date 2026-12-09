import os

# Settings are read at import time. Provide harmless placeholders so the
# offline tests run without a real backend/.env (e.g. in CI). A real .env,
# when present, still wins because pydantic-settings prefers env vars only
# when they are set -- these are set only if missing.
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://test:test@localhost/test")
os.environ.setdefault("GEMINI_API_KEY", "test-key")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import pytest  # noqa: E402

_OPT_IN = {
    "live": ("RUN_LIVE_SAFETY", "calls the real LLM provider; set RUN_LIVE_SAFETY=1"),
    "launch": ("LUMEN_LAUNCH_CHECK", "launch gate; set LUMEN_LAUNCH_CHECK=1 before launch"),
}


def pytest_collection_modifyitems(config, items):
    for item in items:
        for marker, (env_var, reason) in _OPT_IN.items():
            if marker in item.keywords and os.environ.get(env_var) != "1":
                item.add_marker(pytest.mark.skip(reason=reason))
