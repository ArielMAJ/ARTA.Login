from fastapi import Depends
from fastapi.routing import APIRouter

from src.entrypoints import (
    alerts,
    auth,
    external,
    monitoring,
    projects,
    random_response,
    root_response,
    user,
)
from src.utils.projects import project_dependency
from src.utils.rate_limits import requests_limit_dependency

router = APIRouter()
router.include_router(monitoring.router, tags=["Monitoring"])
router.include_router(
    random_response.router, prefix="/random_number", tags=["Random Number"]
)
router.include_router(root_response.router, prefix="", tags=["Root Response"])
router.include_router(
    user.router,
    prefix="/user",
    tags=["User"],
    dependencies=[Depends(requests_limit_dependency), Depends(project_dependency)],
)
router.include_router(
    auth.router,
    prefix="/auth",
    tags=["Auth"],
    dependencies=[Depends(requests_limit_dependency), Depends(project_dependency)],
)
router.include_router(
    external.router,
    prefix="/auth/external",
    tags=["External logins"],
    dependencies=[Depends(requests_limit_dependency), Depends(project_dependency)],
)
router.include_router(
    projects.router,
    prefix="/projects",
    tags=["Apps, for the backoffice"],
    dependencies=[Depends(requests_limit_dependency)],
)
router.include_router(
    alerts.router,
    prefix="/alerts",
    tags=["Emails to the owner, for the backoffice"],
    dependencies=[Depends(requests_limit_dependency)],
)

__all__ = ["router"]
