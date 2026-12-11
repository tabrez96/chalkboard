from flask import Blueprint, current_app, render_template

from chalkboard.auth import public
from chalkboard.backup import KEEP

bp = Blueprint("legal", __name__)


def page(template: str):
    settings = current_app.extensions["chalkboard.settings"]
    return render_template(
        template, contact_email=settings.contact_email, backup_days=KEEP
    )


@bp.get("/terms")
@public
def terms():
    return page("legal/terms.html")


@bp.get("/privacy")
@public
def privacy():
    return page("legal/privacy.html")
