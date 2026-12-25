"""
Entrypoint on Vercel, which has no step to update the database when deploying. So each
new instance does it before its first request. It does nothing when it is up to date, and
only one instance does it at a time.

Previews of other branches don't do it, since they can share the database of production.
"""

import os
from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig

from src.app import get_app
from src.configs.envs import Config
from src.site.app import get_site


def update_database() -> None:
    project = Path(__file__).parent.parent
    alembic = AlembicConfig(project / "alembic.ini")
    alembic.set_main_option("script_location", str(project / "src/database/alembic"))
    command.upgrade(alembic, "head")


if (
    os.getenv("VERCEL_ENV") == "production"
    or os.getenv("VERCEL_GIT_COMMIT_REF") == "dev"
):
    update_database()

app = get_site() if Config.SITE_URL else get_app()
