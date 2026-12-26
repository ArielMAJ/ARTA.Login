"""
Application's and its environment's configuration.
"""

import os

from sqlalchemy import URL, AsyncAdaptedQueuePool, NullPool

from src.configs.projects import Project, read_projects


class DatabaseConfig:
    """Database configuration."""

    DATABASE_DRIVERNAME = os.getenv("DATABASE_DRIVERNAME", "postgresql+asyncpg")
    POSTGRES_USER = os.getenv("POSTGRES_USER", "postgres")
    POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "postgres")
    POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
    POSTGRES_PORT = os.getenv("POSTGRES_PORT", "5432")
    POSTGRES_DATABASE = os.getenv("POSTGRES_DATABASE", "postgres")
    POSTGRES_URI = (
        f"{DATABASE_DRIVERNAME}:"
        f"//{POSTGRES_USER}:{POSTGRES_PASSWORD}"
        f"@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DATABASE}"
    )
    DB_URL = URL(
        drivername=DATABASE_DRIVERNAME,
        username=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        host=POSTGRES_HOST,
        port=POSTGRES_PORT,
        database=POSTGRES_DATABASE,
        query={},
    )
    POSTGRES_ECHO = os.getenv("POSTGRES_ECHO", "false").lower() == "true"
    POOL_PRE_PING = os.getenv("POOL_PRE_PING", True)
    POOL_SIZE = int(os.getenv("POOL_SIZE", 5))
    MAX_OVERFLOW = int(os.getenv("MAX_OVERFLOW", 10))

    DATABASE_ENABLE_CONNECTION_POOLING = (
        os.getenv("DATABASE_ENABLE_CONNECTION_POOLING", "true").lower() == "true"
    )

    _POOLING_ARGS = (
        {
            "poolclass": AsyncAdaptedQueuePool,
            "pool_size": POOL_SIZE,
            "max_overflow": MAX_OVERFLOW,
        }
        if DATABASE_ENABLE_CONNECTION_POOLING
        else {
            "poolclass": NullPool,
        }
    )

    ENGINE_ARGS = {
        "echo": POSTGRES_ECHO,
        "pool_pre_ping": POOL_PRE_PING,
        **_POOLING_ARGS,
    }


class AuthConfig:
    SECRET_KEY: str = os.getenv("SECRET_KEY")
    ALGORITHM: str = os.getenv("ALGORITHM")
    REDIS_URL: str = os.getenv("REDIS_URL", "")
    """Knows which logins work. Without it nobody gets in."""


class NotificationsConfig:
    """
    ARTA.Notifications, which sends emails. Without it accounts don't need to confirm
    their emails.
    """

    URL: str = os.getenv("NOTIFICATIONS_URL", "").rstrip("/")
    API_KEY: str = os.getenv("NOTIFICATIONS_API_KEY", "")
    BYPASS_SECRET: str = os.getenv("NOTIFICATIONS_BYPASS_SECRET", "")
    """Opens Vercel's protection of the service. Only needed on Vercel."""
    APP_URL: str = os.getenv("APP_URL", "").rstrip("/")
    """Site with the pages that the links of the emails open"""


class ProvidersConfig:
    """
    The site needs all of them. The API only needs the ids, which are public, to know
    what the backoffice can turn on.
    """

    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    APPLE_CLIENT_ID: str = os.getenv("APPLE_CLIENT_ID", "").strip()
    """The Services ID, and not the id of an app of a phone"""
    APPLE_TEAM_ID: str = os.getenv("APPLE_TEAM_ID", "").strip()
    APPLE_KEY_ID: str = os.getenv("APPLE_KEY_ID", "").strip()
    APPLE_PRIVATE_KEY: str = (
        os.getenv("APPLE_PRIVATE_KEY", "").replace("\\n", "\n").strip()
    )
    """What is inside the .p8 file, in many lines or in one with `\\n`"""
    GITHUB_CLIENT_ID: str = os.getenv("GITHUB_CLIENT_ID", "").strip()
    """Of an OAuth app, and not of a GitHub App"""
    GITHUB_CLIENT_SECRET: str = os.getenv("GITHUB_CLIENT_SECRET", "").strip()


class Config:
    """Base configuration."""

    ENVIRONMENT = os.getenv("ENVIRONMENT", "DEV")
    DEBUG = ENVIRONMENT == "DEV"
    TESTING = ENVIRONMENT == "TEST"

    ENABLE_DOCS = os.getenv("ENABLE_DOCS", "false").lower() == "true"
    """Shows /docs, for development"""

    HOST = os.getenv("APPLICATION_HOST", "127.0.0.1")
    PORT = int(os.getenv("APPLICATION_PORT", "3000"))
    WORKERS_COUNT = int(os.getenv("WORKERS_COUNT", "1"))
    RELOAD = os.getenv("RELOAD", "true").lower() == "true"
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
    DATABASE: DatabaseConfig = DatabaseConfig()
    NOTIFICATIONS: NotificationsConfig = NotificationsConfig()
    AUTH: AuthConfig = AuthConfig()
    PROVIDERS: ProvidersConfig = ProvidersConfig()
    EMAIL_WAIT_SECONDS: int = int(os.getenv("EMAIL_WAIT_SECONDS") or 60)
    """Between two emails of the same kind that someone asks for. 0 doesn't wait"""
    SITE_URL: str = os.getenv("SITE_URL", "").rstrip("/")
    """Address of the pages of the ARTA account. With it, only they run, without the API"""
    ARTA_SITE_URL: str = os.getenv("ARTA_SITE_URL", "").rstrip("/")
    """In the API: where the site of the ARTA account is, for the apps that accept it"""
    SITE_CONTACT: str = os.getenv("SITE_CONTACT", "").strip()
    """Email that answers for the data of people, in the page about privacy"""
    ADMIN_KEYS_SHA256: tuple[str, ...] = tuple(
        key.strip().lower()
        for key in os.getenv("ADMIN_KEYS_SHA256", "").split(",")
        if key.strip()
    )
    """Of the keys of the backoffice, which changes every app. Never the keys"""
    ADMIN_IDS: tuple[str, ...] = tuple(
        one.strip().lower()
        for one in os.getenv("ADMIN_IDS", "").split(",")
        if one.strip()
    )
    """
    Public ids of the ARTA accounts that enter the backoffice, the same as in its server.
    Only they see it in the list of apps. Letting them in is up to the backoffice
    """
    ADMIN_APP: str = os.getenv("ADMIN_APP", "").strip() or "backoffice"
    """Id of the app that is only shown to them"""
    OWNER_LANGUAGE: str = os.getenv("OWNER_LANGUAGE", "").strip() or "en"
    """Of the emails to who takes care of the platform"""
    PROJECTS: tuple[Project, ...] = read_projects(os.getenv("PROJECTS", ""))


class TestConfig(Config):
    """Test configuration."""

    ENVIRONMENT = "test"
    TESTING = True
    DEBUG = False
    PRESERVE_CONTEXT_ON_EXCEPTION = False
