from typing import Annotated

from fastapi import Depends, Header, Request

from src.configs.envs import Config
from src.configs.projects import Project, find_project
from src.exceptions.http_exceptions import UnknownProjectException
from src.utils.rate_limits import WRONG_KEYS, address_of


async def project_dependency(
    request: Request, api_key: str = Header("", alias="API-KEY")
) -> Project:
    """The project that is asking, which only its key says."""
    project = find_project(Config.PROJECTS, api_key)
    if not project:
        await WRONG_KEYS.consume(address_of(request))
        raise UnknownProjectException()
    return project


CurrentProject = Annotated[Project, Depends(project_dependency)]
