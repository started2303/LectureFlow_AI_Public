import os

# Do not inherit user TLS key logging in test subprocesses or HTTP clients.
os.environ.pop('SSLKEYLOGFILE', None)

import pytest


@pytest.fixture(autouse=True)
def no_live_notes_in_unit_tests(monkeypatch):
    """Unit pipeline fixtures must never launch an unmocked local notes model."""
    from app.config import settings
    monkeypatch.setattr(settings,'deep_academic_notes',False)
    monkeypatch.setattr(settings,'ollama_autostart',False)
