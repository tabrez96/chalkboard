from datetime import UTC, datetime
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    after_this_request,
    current_app,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_wtf import FlaskForm
from sqlalchemy import Select, select, update
from wtforms import PasswordField, StringField
from wtforms.validators import DataRequired, EqualTo, InputRequired, Length

from chalkboard import invites
from chalkboard.db import get_session
from chalkboard.models import Teacher
from chalkboard.passwords import (
    MIN_LENGTH,
    check_unknown_user,
    hash_password,
    needs_rehash,
    normalise_email,
    verify_password,
)

bp = Blueprint("auth", __name__)

PUBLIC_ENDPOINTS = {"static"}


def public(view):
    """Mark a view as reachable without signing in."""
    view.is_public = True
    return view


def require_sign_in():
    """Default-deny guard: every view needs a signed-in teacher unless it is marked @public."""
    g.teacher = None
    teacher_id = session.get("teacher_id")
    if teacher_id:
        g.teacher = get_session().get(Teacher, teacher_id)
        if g.teacher is None or session.get("epoch", 0) != g.teacher.session_epoch:
            g.teacher = None
            session.clear()
    if request.endpoint is None:
        return None
    view = current_app.view_functions[request.endpoint]
    if request.endpoint in PUBLIC_ENDPOINTS or getattr(view, "is_public", False):
        return None
    if g.teacher is None:
        target = None
        if request.method == "GET":
            target = request.full_path if request.query_string else request.path
        return redirect(url_for("auth.login", next=target))
    return None


def sign_in(teacher: Teacher) -> None:
    session.clear()
    session["teacher_id"] = teacher.id
    session["epoch"] = teacher.session_epoch
    session.permanent = True


def current_teacher() -> Teacher:
    teacher = g.get("teacher")
    if teacher is None:
        raise RuntimeError("no signed-in teacher")
    return teacher


def teacher_select(model) -> Select:
    """A select over a teacher-owned model, limited to the signed-in teacher's rows."""
    return select(model).where(model.teacher_id == current_teacher().id)


def is_safe_next(target: str | None) -> bool:
    if not target or not target.startswith("/"):
        return False
    if target.startswith(("//", "/\\")):
        return False
    parts = urlsplit(target)
    return not parts.scheme and not parts.netloc


def home_url(teacher: Teacher) -> str:
    if (
        teacher.last_subject_id is not None
        and "today.show" in current_app.view_functions
    ):
        return url_for("today.show", subject_id=teacher.last_subject_id)
    return url_for("subjects.index")


class LoginForm(FlaskForm):
    email = StringField("Email", validators=[DataRequired()])
    password = PasswordField("Password", validators=[InputRequired()])


@bp.route("/login", methods=["GET", "POST"])
@public
def login():
    if g.teacher is not None and request.method == "GET":
        return redirect(home_url(g.teacher))
    form = LoginForm()
    if form.validate_on_submit():
        db = get_session()
        teacher = db.scalar(
            select(Teacher).where(Teacher.email == normalise_email(form.email.data))
        )
        if teacher is None:
            check_unknown_user(form.password.data)
        elif verify_password(teacher.password_hash, form.password.data):
            if needs_rehash(teacher.password_hash):
                # Only replace the hash we verified, so a reset that landed meanwhile stays.
                verified_hash = teacher.password_hash
                db.execute(
                    update(Teacher)
                    .where(
                        Teacher.id == teacher.id,
                        Teacher.password_hash == verified_hash,
                    )
                    .values(password_hash=hash_password(form.password.data))
                )
                db.commit()
            sign_in(teacher)
            target = request.args.get("next")
            return redirect(target if is_safe_next(target) else home_url(teacher))
    if request.method == "POST":
        return render_template("auth/login.html", form=form, error=True), 401
    return render_template("auth/login.html", form=form, error=False)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


def strip(value):
    return value.strip() if value else value


class AcceptInviteForm(FlaskForm):
    name = StringField(
        "Your name",
        filters=[strip],
        validators=[DataRequired("Enter your name"), Length(max=100)],
    )
    password = PasswordField(
        "Password",
        validators=[
            InputRequired("Choose a password"),
            Length(min=MIN_LENGTH, message=f"Use at least {MIN_LENGTH} characters"),
        ],
    )
    confirm = PasswordField(
        "Confirm password",
        validators=[EqualTo("password", message="The passwords don't match")],
    )


def invite_page(state: str, form=None, invite=None, status: int = 200):
    page = render_template("auth/invite.html", state=state, form=form, invite=invite)
    return page, status


@bp.route("/invite/<token>", methods=["GET", "POST"])
@public
def accept_invite(token):
    @after_this_request
    def no_referrer(response):
        # The token is in the URL, so never pass it on in a Referer header.
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    db = get_session()
    now = datetime.now(UTC)
    invite = invites.find_by_token(db, token)
    state = invites.link_state(db, invite, now)
    if state != "ok":
        return invite_page(state, status=404 if state == "invalid" else 410)
    form = AcceptInviteForm()
    if request.method == "POST":
        if not form.validate_on_submit():
            return invite_page("ok", form, invite, 400)
        try:
            teacher = invites.accept_invite(
                db, invite, form.name.data, form.password.data, now
            )
        except invites.InviteError as exc:
            return invite_page(str(exc), status=410)
        db.commit()
        sign_in(teacher)
        return redirect(url_for("subjects.index"))
    return invite_page("ok", form, invite)
