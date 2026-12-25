import shutil
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import Studio, app, get_studio
from app.providers import MockProvider

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path) -> Settings:
    data_dir = tmp_path / "data"  # own copy, because the database is created next to the CSV files
    shutil.copytree(ROOT / "data", data_dir, ignore=shutil.ignore_patterns("*.db"))
    return Settings(
        provider="mock",
        openai_model="",
        openai_base_url=None,
        assistants_dir=ROOT / "assistants",
        skills_dir=ROOT / "skills",
        knowledge_dir=ROOT / "knowledge",
        data_dir=data_dir,
        experiments_dir=ROOT / "experiments",
        reports_dir=tmp_path / "reports",
        policy_file=ROOT / "policy.yaml",
        fixed_today=date(2026, 12, 28),
    )


@pytest.fixture
def studio(settings) -> Studio:
    return Studio(settings, provider=MockProvider())


@pytest.fixture
def client(studio):
    app.dependency_overrides[get_studio] = lambda: studio
    yield TestClient(app)
    app.dependency_overrides.clear()
