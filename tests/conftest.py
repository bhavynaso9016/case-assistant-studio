from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import Studio, app, get_studio
from app.providers import MockProvider

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        provider="mock",
        claude_model="claude-opus-5-5",
        claude_fallbacks=True,
        assistants_dir=ROOT / "assistants",
        knowledge_dir=ROOT / "knowledge",
        experiments_dir=ROOT / "experiments",
        reports_dir=tmp_path / "reports",
    )


@pytest.fixture
def studio(settings) -> Studio:
    return Studio(settings, provider=MockProvider())


@pytest.fixture
def client(studio):
    app.dependency_overrides[get_studio] = lambda: studio
    yield TestClient(app)
    app.dependency_overrides.clear()
