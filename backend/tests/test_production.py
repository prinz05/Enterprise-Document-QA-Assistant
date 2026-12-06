"""ENVIRONMENT=production refuses to start with insecure defaults."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import make_settings

GOOD_SECRET = "x" * 40
GOOD_DB = "postgresql+asyncpg://rag:a-real-password@db:5432/rag"


def prod(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "environment": "production",
        "jwt_secret": GOOD_SECRET,
        "database_url": GOOD_DB,
        "llm_provider": "bedrock",
        "app_base_url": "https://docs.example.com",
        "mail_provider": "smtp",
        "smtp_host": "mail.example.com",
    }
    values.update(overrides)
    return Settings(**values)


def test_development_has_no_problems_even_with_defaults():
    assert Settings(_env_file=None).production_problems() == []


def test_a_proper_production_configuration_is_accepted():
    assert prod().production_problems() == []


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"jwt_secret": None}, "JWT_SECRET"),
        ({"jwt_secret": "short"}, "JWT_SECRET"),
        ({"database_url": "postgresql+asyncpg://rag:rag@db:5432/rag"}, "DATABASE_URL"),
        ({"database_url": "postgresql+asyncpg://rag@db:5432/rag"}, "DATABASE_URL"),
        ({"llm_provider": "fake"}, "LLM_PROVIDER"),
        ({"app_base_url": "http://localhost:3000"}, "APP_BASE_URL"),
        ({"app_base_url": "http://docs.example.com"}, "https"),
        ({"mail_provider": "console"}, "MAIL_PROVIDER"),
        ({"smtp_host": None}, "SMTP_HOST"),
    ],
)
def test_each_insecure_setting_is_reported(overrides, fragment):
    problems = prod(**overrides).production_problems()
    assert any(fragment in p for p in problems), problems


def test_the_server_refuses_to_start_and_lists_every_problem(tmp_path):
    settings = make_settings(tmp_path, environment="production", jwt_secret=None)
    with pytest.raises(RuntimeError) as error, TestClient(create_app(settings)):
        pass
    message = str(error.value)
    assert "Refusing to start" in message and "JWT_SECRET" in message and "LLM_PROVIDER" in message
