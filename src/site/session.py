"""Who is logged in to the ARTA account, in this browser."""

from fastapi import Request

from src.configs.envs import Config
from src.configs.projects import Project
from src.exceptions.http_exceptions import CredentialsException
from src.database.models.users import User
from src.services.auth import AuthService, Login
from src.site.pages import cookie_name
from src.utils.rate_limits import CONFIRMATION, wait_left

ARTA = Project(id="arta", app_url=Config.SITE_URL, one_login=False)
"""The accounts that are of no app. A person can be logged in on many devices"""
COOKIE = cookie_name("arta")


async def login_of(request: Request) -> Login | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    try:
        return await AuthService.login_of(ARTA, token)
    except CredentialsException:
        return None


async def wait_of(user: User) -> int:
    """How many seconds until this person can ask for another link to confirm the email."""
    if user.is_email_confirmed:
        return 0
    return await wait_left(CONFIRMATION, str(user.id))
