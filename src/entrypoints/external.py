"""Accounts of somewhere else, for the servers of the apps."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, status

from src.database.models.users import User
from src.schemas.external import (
    ExternalCode,
    ExternalLogins,
    ExternalNewAccount,
    ExternalOpened,
    ExternalProvider,
    ExternalTicketAndPassword,
)
from src.services.auth import AuthService
from src.services.external_service import ExternalService
from src.services.signup_service import SignupService
from src.utils.projects import CurrentProject
from src.utils.visitors import CurrentVisitor

router = APIRouter()
CurrentUser = Annotated[User, Depends(AuthService.get_current_active_user)]


async def _enter(project, user: User) -> ExternalOpened:
    token, expires_at = await AuthService.start_session(project, user)
    return ExternalOpened(access_token=token, expires_at=expires_at)


@router.post("/open")
async def open_with(
    project: CurrentProject,
    given: ExternalCode,
    visitor: CurrentVisitor,
    authorization: str = Header(""),
) -> ExternalOpened:
    """
    Logs in with the code that came back from the site, of ARTA, Google or Apple. With a
    login in the request, connects both. When something is missing, it says what, with a ticket.
    """
    current = None
    kind, _, token = authorization.partition(" ")
    if kind.lower() == "bearer":
        current = (await AuthService.login_of(project, token)).user
    opened = await ExternalService(project).open(
        given.code, given.code_verifier, given.redirect_uri, current
    )
    if opened.user:
        if current:
            await SignupService.tell(project, opened.user, visitor)
        return await _enter(project, opened.user)
    return ExternalOpened(
        missing=opened.missing, ticket=opened.ticket, email=opened.email
    )


@router.post("/create")
async def create(
    project: CurrentProject, given: ExternalNewAccount, visitor: CurrentVisitor
) -> ExternalOpened:
    user = await ExternalService(project).create(given.ticket, given.send_email)
    await SignupService.tell(project, user, visitor)
    return await _enter(project, user)


@router.post("/connect")
async def connect(
    project: CurrentProject,
    given: ExternalTicketAndPassword,
    visitor: CurrentVisitor,
) -> ExternalOpened:
    user = await ExternalService(project).connect(given.ticket, given.password.strip())
    await SignupService.tell(project, user, visitor)
    return await _enter(project, user)


@router.get("")
async def show(user: CurrentUser) -> ExternalLogins:
    return ExternalLogins(
        providers=await ExternalService.providers_of(user),
        has_password=user.has_password,
    )


@router.post("/disconnect", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    project: CurrentProject, user: CurrentUser, given: ExternalProvider
) -> None:
    await ExternalService(project).disconnect(user, given.provider.value)
