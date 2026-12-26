"""The emails about new accounts, for the backoffice to turn on and off."""

from fastapi import APIRouter, Depends

from src.entrypoints.projects import admin_dependency
from src.schemas.alerts import AlertsIn, AlertsOut
from src.services.signup_service import SignupService

router = APIRouter(dependencies=[Depends(admin_dependency)])


@router.get("")
async def show() -> AlertsOut:
    return AlertsOut(signups=await SignupService.is_on())


@router.put("")
async def change(new: AlertsIn) -> AlertsOut:
    await SignupService.turn(new.signups, new.by)
    return AlertsOut(signups=new.signups)
