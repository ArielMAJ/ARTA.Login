"""
Registers the apps, when the backoffice can't. It uses the database of the settings:

    python -m src.manage_apps add edgesimpy "EdgeSimPy.Web" https://app.example.com password
    python -m src.manage_apps methods edgesimpy password google
    python -m src.manage_apps redirects edgesimpy https://app.example.com/login/arta
    python -m src.manage_apps login-url edgesimpy https://app.example.com/login/arta
    python -m src.manage_apps new-key edgesimpy
    python -m src.manage_apps list
"""

import argparse
import asyncio

from fastapi_async_sqlalchemy import SQLAlchemyMiddleware, db

from src.configs.envs import Config
from src.database.models.apps import App
from src.services.app_service import METHODS, AppService


def read_arguments(arguments: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m src.manage_apps")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="Registers an app, and shows its key")
    add.add_argument("id")
    add.add_argument("name")
    add.add_argument("url")
    add.add_argument("methods", nargs="+", choices=METHODS)
    add.add_argument(
        "--key-sha256",
        help="Of a key that already exists, which `make project-key` makes",
    )
    methods = commands.add_parser("methods", help="Changes the types of login")
    methods.add_argument("id")
    methods.add_argument("methods", nargs="+", choices=METHODS)
    redirects = commands.add_parser(
        "redirects", help="Changes where the login with the ARTA account can answer"
    )
    redirects.add_argument("id")
    redirects.add_argument("uris", nargs="*")
    login_url = commands.add_parser(
        "login-url", help="Page that begins that login, for the list of apps"
    )
    login_url.add_argument("id")
    login_url.add_argument("url", nargs="?")
    new_key = commands.add_parser("new-key", help="Another key. The others still work")
    new_key.add_argument("id")
    commands.add_parser("list", help="Shows the apps")
    return parser.parse_args(arguments)


async def run(arguments: argparse.Namespace) -> list[str]:
    async with db(commit_on_exit=True):
        if arguments.command == "list":
            return [
                f"{app.slug}  {app.app_url}  {', '.join(app.login_methods)}"
                for app in await App.get_all()
            ]
        if arguments.command == "methods":
            app = await AppService.set_methods(arguments.id, arguments.methods)
            return [f"{app.slug}: {', '.join(app.login_methods)}"]
        if arguments.command != "add":
            app = await App.get(slug=arguments.id)
            if not app:
                raise ValueError(f"There is no app {arguments.id}")
            if arguments.command == "redirects":
                await AppService.set_redirects(app, arguments.uris)
                return [f"{app.slug}: {', '.join(app.redirect_uris) or 'none'}"]
            if arguments.command == "login-url":
                await AppService.set_login_url(app, arguments.url)
                return [f"{app.slug}: {app.login_url or 'none'}"]
            key = await AppService.new_key(app)
        else:
            _, key = await AppService.register(
                arguments.id,
                arguments.name,
                arguments.url,
                arguments.methods,
                arguments.key_sha256,
            )
            if not key:
                return [f"{arguments.id}: registered with the key that you have"]
        return [f"Key, only for the server of the app: {key}", "It isn't shown again."]


if __name__ == "__main__":
    SQLAlchemyMiddleware(
        None, db_url=Config.DATABASE.DB_URL, engine_args=Config.DATABASE.ENGINE_ARGS
    )
    try:
        print("\n".join(asyncio.run(run(read_arguments()))))
    except ValueError as problem:
        raise SystemExit(str(problem)) from None
