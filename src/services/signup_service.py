"""Tells who takes care of the platform about each new account."""

from fastapi_async_sqlalchemy import db
from sqlalchemy import select

from src.configs.projects import LoginMethod, Project
from src.database.models.apps import App
from src.database.models.identities import Identity
from src.database.models.switches import SIGNUP_EMAILS
from src.database.models.users import User
from src.services.owner_service import OwnerService
from src.utils.afterwards import afterwards
from src.utils.visitors import Visitor

ARTA = "ARTA account"
MOST_APPS = 20


class SignupService:
    @staticmethod
    async def tell(project: Project, user: User, visitor: Visitor) -> None:
        if not OwnerService.has_emails() or not await OwnerService.is_on(SIGNUP_EMAILS):
            return
        words = OwnerService.words()
        methods, none = words["methods"], words["none"]
        linked = [
            identity.provider for identity in await Identity.get_all(user_id=user.id)
        ]
        method = linked[0] if linked and not user.has_password else LoginMethod.PASSWORD
        # The accounts of no app are the ARTA ones
        found = await db.session.scalars(
            select(App.name)
            .select_from(User)
            .join(App, App.id == User.app_id, isouter=True)
            .where(User.email == user.email, User.id != user.id)
        )
        others = sorted({name or ARTA for name in found})[:MOST_APPS]
        # A project of the settings shares the ARTA accounts, but isn't the site of them
        app = project.name or (ARTA if project.id == "arta" else project.id)
        name = user.name or words["unknown"]
        said = {
            "email": user.email,
            "app": app,
            "method": methods[method],
            "linked": ", ".join(methods[one] for one in linked) or none,
            "other_apps": ", ".join(others) or none,
            "confirmed": words["yes" if user.is_email_confirmed else "no"],
            "location": visitor.location,
            "ip": visitor.ip,
            "device": visitor.device,
            "language": user.language,
        }
        await afterwards(
            OwnerService.send(
                words["signup"]["subject"].format(app=app),
                words["signup"]["text"].format(name=name),
                name,
                said,
                f"signup:{user.public_id}",
            )
        )
