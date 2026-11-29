from flask import Blueprint, render_template

from chalkboard.auth import public

bp = Blueprint("guide", __name__)


@bp.get("/guide")
@public
def show():
    return render_template("guide/index.html")
