import importlib

import pytest
from alembic import command
from fastapi import FastAPI


def test_app_is_fastapi_app():
    from src.vercel import app

    assert isinstance(app, FastAPI)
    assert app.title == "fastapi-backend-template"


@pytest.mark.parametrize(
    "environment, branch, updates",
    [
        ("production", "main", 1),
        ("preview", "dev", 1),
        ("preview", "feature/anything", 0),
        (None, None, 0),
    ],
)
def test_only_production_and_dev_update_the_database(
    monkeypatch, environment, branch, updates
):
    import src.vercel

    for name, value in (
        ("VERCEL_ENV", environment),
        ("VERCEL_GIT_COMMIT_REF", branch),
    ):
        if value:
            monkeypatch.setenv(name, value)
        else:
            monkeypatch.delenv(name, raising=False)
    calls = []
    monkeypatch.setattr(command, "upgrade", lambda *_: calls.append(1))
    importlib.reload(src.vercel)
    assert len(calls) == updates
