"""The emails to who takes care of the platform, for the backoffice to turn on and off."""

from fastapi import APIRouter, Depends

from src.database.models.switches import LIMIT_EMAILS, SIGNUP_EMAILS
from src.entrypoints.projects import admin_dependency
from src.schemas.alerts import AlertsIn, AlertsOut
from src.services.owner_service import OwnerService

router = APIRouter(dependencies=[Depends(admin_dependency)])


@router.get("")
async def show() -> AlertsOut:
    return AlertsOut(
        signups=await OwnerService.is_on(SIGNUP_EMAILS),
        limits=await OwnerService.is_on(LIMIT_EMAILS),
    )


@router.put("")
async def change(new: AlertsIn) -> AlertsOut:
    for name, is_on in ((SIGNUP_EMAILS, new.signups), (LIMIT_EMAILS, new.limits)):
        if is_on is not None:
            await OwnerService.turn(name, is_on, new.by)
    return await show()
