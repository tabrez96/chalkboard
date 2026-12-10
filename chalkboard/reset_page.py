from datetime import UTC, datetime

from flask import (
    Blueprint,
    after_this_request,
    redirect,
    render_template,
    request,
)
from flask_wtf import FlaskForm
from wtforms import PasswordField, StringField
from wtforms.validators import DataRequired, EqualTo, InputRequired, Length

from chalkboard import password_resets
from chalkboard.auth import home_url, public, sign_in, strip
from chalkboard.db import get_session
from chalkboard.passwords import MIN_LENGTH

bp = Blueprint("resets", __name__)

SENT = "If that address has an account, we sent a link."


class ForgotForm(FlaskForm):
    email = StringField(
        "Email",
        filters=[strip],
        validators=[
            DataRequired("Enter your email"),
            Length(max=254, message="Enter a valid email"),
        ],
    )


class ResetForm(FlaskForm):
    password = PasswordField(
        "New password",
        validators=[
            InputRequired("Choose a password"),
            Length(min=MIN_LENGTH, message=f"Use at least {MIN_LENGTH} characters"),
        ],
    )
    confirm = PasswordField(
        "Confirm password",
        validators=[EqualTo("password", message="The passwords don't match")],
    )


@bp.route("/forgot-password", methods=["GET", "POST"])
@public
def forgot():
    form = ForgotForm()
    if form.validate_on_submit():
        db = get_session()
        # The result is ignored on purpose: limited, unknown and known emails all get the same page.
        password_resets.request_reset(
            db, form.email.data, request.remote_addr or "", datetime.now(UTC)
        )
        db.commit()
        return render_template("auth/forgot.html", form=form, sent=True, message=SENT)
    status = 400 if request.method == "POST" else 200
    return render_template("auth/forgot.html", form=form, sent=False), status


def render_reset(state: str, form=None, email=None, status: int = 200):
    page = render_template(
        "auth/reset.html",
        state=state,
        form=form,
        email=email,
        min_length=MIN_LENGTH,
    )
    return page, status


@bp.route("/reset/<token>", methods=["GET", "POST"])
@public
def reset(token):
    @after_this_request
    def no_referrer(response):
        # The token is in the URL, so never pass it on in a Referer header.
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    db = get_session()
    now = datetime.now(UTC)
    link = password_resets.find_by_token(db, token)
    state = password_resets.link_state(link, now)
    if state != "ok":
        return render_reset(state, status=404 if state == "invalid" else 410)
    form = ResetForm()
    email = link.teacher.email
    if request.method == "POST":
        if not form.validate_on_submit():
            return render_reset("ok", form, email, 400)
        try:
            teacher = password_resets.complete_reset(db, link, form.password.data, now)
        except password_resets.ResetError as exc:
            return render_reset(str(exc), status=410)
        db.commit()
        sign_in(teacher)
        return redirect(home_url(teacher))
    return render_reset("ok", form, email)
