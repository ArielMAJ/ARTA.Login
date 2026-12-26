"""The apps, for the backoffice, with a key that no app has."""

from secrets import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from src.configs.envs import Config
from src.configs.projects import hash_key
from src.database.models.apps import App
from src.exceptions.http_exceptions import NotFoundException, UnknownProjectException
from src.schemas.projects import (
    AccountOut,
    AccountsIn,
    ActiveIn,
    ByIn,
    ChangeOut,
    NewKeyOut,
    ProjectChange,
    ProjectIn,
    ProjectOut,
)
from src.services.app_service import WrongApp
from src.services.project_service import ProjectService
from src.utils.rate_limits import WRONG_KEYS, address_of


async def admin_dependency(
    request: Request, given: str = Header("", alias="API-KEY")
) -> None:
    hashed = hash_key(given)
    # Always all of them, so the time it takes says nothing
    if not any([compare_digest(hashed, one) for one in Config.ADMIN_KEYS_SHA256]):
        await WRONG_KEYS.consume(address_of(request))
        raise UnknownProjectException()


router = APIRouter(dependencies=[Depends(admin_dependency)])


async def _known(project: str) -> App:
    app = await App.get(slug=project)
    if not app:
        raise NotFoundException(App)
    return app


Known = Annotated[App, Depends(_known)]


def _refused(wrong: WrongApp) -> HTTPException:
    is_conflict = wrong.what in ("exists", "first", "keys", "last_key")
    return HTTPException(
        status.HTTP_409_CONFLICT
        if is_conflict
        else status.HTTP_422_UNPROCESSABLE_ENTITY,
        [{"msg": str(wrong), "type": wrong.what}],
    )


@router.get("")
async def get_projects() -> list[ProjectOut]:
    return await ProjectService.all()


@router.post("", status_code=201)
async def add_project(new: ProjectIn) -> NewKeyOut:
    """Answers its first key, which can't be seen again."""
    try:
        return await ProjectService.add(new)
    except WrongApp as wrong:
        raise _refused(wrong) from None


@router.put("/{project}", status_code=204)
async def change_project(app: Known, new: ProjectChange) -> None:
    try:
        await ProjectService.change(app, new)
    except WrongApp as wrong:
        raise _refused(wrong) from None


@router.put("/{project}/active", status_code=204)
async def turn(app: Known, new: ActiveIn) -> None:
    await ProjectService.turn(app, new.is_active, new.by)


@router.get("/{project}/changes")
async def get_changes(app: Known) -> list[ChangeOut]:
    return await ProjectService.changes(app)


@router.post("/{project}/accounts/search")
async def find_accounts(app: Known, given: AccountsIn) -> list[AccountOut]:
    """
    Other services only know the ids of the accounts. It is a POST so that no email goes
    in an address.
    """
    return await ProjectService.accounts(app, given.ids, given.email.strip())


@router.post("/{project}/keys", status_code=201)
async def add_key(app: Known, new: ByIn) -> NewKeyOut:
    try:
        return await ProjectService.add_key(app, new.by)
    except WrongApp as wrong:
        raise _refused(wrong) from None


@router.post("/{project}/keys/{key_id}/revoke", status_code=204)
async def revoke_key(app: Known, key_id: int, by: ByIn) -> None:
    """The next request with this key is refused."""
    try:
        if not await ProjectService.revoke_key(app, key_id, by.by):
            raise NotFoundException(App)
    except WrongApp as wrong:
        raise _refused(wrong) from None
