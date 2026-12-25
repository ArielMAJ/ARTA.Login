from typing import Annotated

from fastapi import Depends, Header, Request

from src.configs.envs import Config
from src.configs.projects import LoginMethod, Project
from src.exceptions.http_exceptions import (
    MethodNotAllowedException,
    UnknownProjectException,
)
from src.services.app_service import AppService
from src.utils.rate_limits import WRONG_KEYS, address_of


async def project_dependency(
    request: Request, api_key: str = Header("", alias="API-KEY")
) -> Project:
    """The project that is asking, which only its key says."""
    project = await AppService.project_of(api_key, Config.PROJECTS)
    if not project:
        await WRONG_KEYS.consume(address_of(request))
        raise UnknownProjectException()
    return project


CurrentProject = Annotated[Project, Depends(project_dependency)]
"""
The projects whose people log in here. Nobody can register one from the internet. An app
of the database has accounts of its own, and the ones of the settings share theirs.
"""


async def own_login_dependency(project: CurrentProject) -> Project:
    if LoginMethod.PASSWORD not in project.login_methods:
        raise MethodNotAllowedException()
    return project


OwnLoginProject = Annotated[Project, Depends(own_login_dependency)]
"""One where people can have an email and a password"""
