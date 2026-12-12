from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask import session as browser_session
from flask_wtf import FlaskForm
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from wtforms import StringField, ValidationError
from wtforms.validators import URL, AnyOf, DataRequired, Length, Regexp

from chalkboard import invites, jobs, mail, my_data
from chalkboard.ai import (
    Health,
    OllamaConfig,
    config_for,
    model_client,
    record_status,
)
from chalkboard.auth import current_teacher, is_safe_next, teacher_select
from chalkboard.backup import backup_time, latest_backup
from chalkboard.data_deletion import (
    OwnerHasTeachers,
    delete_account,
    delete_everything,
    delete_subject,
    other_teacher_count,
    subject_counts,
)
from chalkboard.db import get_session
from chalkboard.models import AllowedSite, Invite, Job, Subject, Teacher
from chalkboard.reembed import has_chunks, start_reembed
from chalkboard.sites import (
    ADD_MESSAGE,
    InvalidSite,
    normalise_domain,
    subjects_by_site,
)

THEMES = ("light", "dark", "system")
MODEL_NAME = r"^[A-Za-z0-9._:/-]+$"
MODEL_MESSAGE = "Use the model name as Ollama lists it, e.g. qwen3.5:9b"
URL_MESSAGE = "Enter an address like http://192.168.1.40:11434"
DELETE_MESSAGE = "Type DELETE to confirm"
OWNER_MESSAGE = (
    "You run this server for other teachers, "
    "so your account can't be deleted while they have accounts."
)

bp = Blueprint("settings", __name__, url_prefix="/settings")


class ThemeForm(FlaskForm):
    theme = StringField(validators=[AnyOf(THEMES)])
    next = StringField()


class SidebarForm(FlaskForm):
    collapsed = StringField(validators=[AnyOf(["0", "1"])])
    next = StringField()


def strip(value):
    return value.strip() if value else value


def strip_url(value):
    return value.strip().rstrip("/") if value else value


class OllamaForm(FlaskForm):
    ollama_url = StringField(
        "Server address",
        filters=[strip_url],
        validators=[
            DataRequired(),
            Length(max=255),
            URL(require_tld=False, message=URL_MESSAGE),
        ],
    )
    embed_model = StringField(
        "Embedding model",
        filters=[strip],
        validators=[
            DataRequired(),
            Length(max=100),
            Regexp(MODEL_NAME, message=MODEL_MESSAGE),
        ],
    )
    write_model = StringField(
        "Writing model",
        filters=[strip],
        validators=[
            DataRequired(),
            Length(max=100),
            Regexp(MODEL_NAME, message=MODEL_MESSAGE),
        ],
    )

    def validate_ollama_url(self, field):
        try:
            scheme = urlsplit(field.data).scheme
        except ValueError:
            raise ValidationError(URL_MESSAGE) from None
        if scheme not in ("http", "https"):
            raise ValidationError(URL_MESSAGE)

    @classmethod
    def from_config(cls, config: OllamaConfig) -> OllamaForm:
        return cls(
            formdata=None,
            data={
                "ollama_url": config.url,
                "embed_model": config.embed_model,
                "write_model": config.write_model,
            },
        )

    def config(self) -> OllamaConfig:
        return OllamaConfig(
            self.ollama_url.data, self.embed_model.data, self.write_model.data
        )


class SiteForm(FlaskForm):
    domain = StringField(
        "Add a site",
        filters=[strip],
        validators=[DataRequired(message=ADD_MESSAGE), Length(max=2048)],
    )

    def validate_domain(self, field):
        try:
            field.data = normalise_domain(field.data)
        except InvalidSite as exc:
            raise ValidationError(str(exc)) from None
        taken = get_session().scalar(
            teacher_select(AllowedSite).where(AllowedSite.domain == field.data)
        )
        if taken:
            raise ValidationError(f"{field.data} is already on the list")


class OpenModeForm(FlaskForm):
    allow_any = StringField(validators=[AnyOf(["0", "1"])])


class WebSearchForm(FlaskForm):
    enabled = StringField(validators=[AnyOf(["0", "1"])])


class DeleteAllForm(FlaskForm):
    confirm = StringField(
        DELETE_MESSAGE,
        filters=[strip],
        validators=[
            DataRequired(message=DELETE_MESSAGE),
            AnyOf(["DELETE"], message=DELETE_MESSAGE),
        ],
    )


class DeleteAccountForm(DeleteAllForm):
    pass


def backups_allowed() -> bool:
    # Archives hold every account, so only the owner may make or download them in the browser.
    return current_teacher().is_owner


def latest_export_job() -> Job | None:
    return get_session().scalar(
        teacher_select(Job)
        .where(Job.kind == "export_data")
        .order_by(Job.id.desc())
        .limit(1)
    )


def my_data_context() -> dict:
    settings = current_app.extensions["chalkboard.settings"]
    latest = my_data.latest_export(my_data.export_dir(settings, current_teacher().id))
    job = latest_export_job()
    moment = my_data.export_time(latest) if latest else None
    return {
        "export_job": job,
        "export_active": job is not None and job.state in jobs.ACTIVE_STATES,
        "export_failed": job is not None and job.state == "failed",
        "export_ready": f"{moment.day} {moment:%b}, {moment:%H:%M}" if moment else None,
    }


def active_backup_job() -> Job | None:
    return get_session().scalar(
        teacher_select(Job)
        .where(Job.kind == "backup", Job.state.in_(jobs.ACTIVE_STATES))
        .order_by(Job.id.desc())
        .limit(1)
    )


def last_backup_line(moment: datetime | None, now: datetime) -> str:
    if moment is None:
        return "No backups yet"
    if moment.date() == now.date():
        return f"Last backup: today, {moment:%H:%M} · daily"
    if (now.date() - moment.date()).days == 1:
        return f"Last backup: yesterday, {moment:%H:%M} · daily"
    return f"Last backup: {moment.day} {moment:%b}, {moment:%H:%M} · daily"


def require_owner() -> Teacher:
    teacher = current_teacher()
    if not teacher.is_owner:
        abort(404)
    return teacher


def invite_rows(now: datetime) -> list[tuple[Invite, bool, str]]:
    rows = []
    for invite in invites.open_invites(get_session()):
        d = invite.expires_at.astimezone()
        rows.append((invite, invites.is_expired(invite, now), f"{d.day} {d:%b}"))
    return rows


def render_settings(
    form: OllamaForm,
    result: Health | None = None,
    tested: OllamaConfig | None = None,
    status: int = 200,
    site_form: SiteForm | None = None,
    delete_form: DeleteAllForm | None = None,
    account_form: DeleteAccountForm | None = None,
    account_error: str | None = None,
    confirm_subject: Subject | None = None,
    confirm_embed: OllamaConfig | None = None,
    invite_error: str | None = None,
    invite_email: str = "",
):
    session = get_session()
    teacher = current_teacher()
    allowed = backups_allowed()
    latest = (
        latest_backup(current_app.extensions["chalkboard.settings"].backup_dir)
        if allowed
        else None
    )
    return (
        render_template(
            "settings/index.html",
            active="settings",
            ollama_form=form,
            result=result,
            tested=tested,
            site_form=site_form or SiteForm(formdata=None),
            sites=get_session()
            .scalars(teacher_select(AllowedSite).order_by(AllowedSite.domain))
            .all(),
            site_subjects=subjects_by_site(teacher),
            backups_allowed=allowed,
            backup_line=(
                last_backup_line(
                    backup_time(latest) if latest else None, datetime.now()
                )
                if allowed
                else None
            ),
            has_backup=latest is not None,
            backup_job=active_backup_job() if allowed else None,
            **my_data_context(),
            subjects=session.scalars(
                teacher_select(Subject).order_by(Subject.name)
            ).all(),
            delete_form=delete_form or DeleteAllForm(formdata=None),
            account_form=account_form or DeleteAccountForm(formdata=None),
            account_error=account_error,
            account_blocked=(
                other_teacher_count(session, teacher) if teacher.is_owner else 0
            ),
            confirm_subject=confirm_subject,
            subject_counts=(
                subject_counts(session, confirm_subject) if confirm_subject else None
            ),
            confirm_embed=confirm_embed,
            invite_rows=invite_rows(datetime.now(UTC)) if teacher.is_owner else [],
            invite_error=invite_error,
            invite_email=invite_email,
        ),
        status,
    )


def run_check(config: OllamaConfig) -> Health:
    client = model_client(current_teacher(), config=config)
    try:
        return client.health()
    finally:
        client.close()


def back(target: str | None, default: str):
    return redirect(target if is_safe_next(target) else default)


@bp.get("")
def show():
    form = OllamaForm.from_config(config_for(current_teacher()))
    return render_settings(form)


@bp.post("/ollama")
def ollama():
    teacher = current_teacher()
    form = OllamaForm()
    action = request.form.get("action")
    if action not in ("test", "save"):
        abort(400)
    if not form.validate_on_submit():
        return render_settings(form, status=400)
    config = form.config()
    saved = config_for(teacher)
    if action == "test":
        health = run_check(config)
        if config == saved:
            record_status(teacher, health)
            get_session().commit()
        return render_settings(form, result=health, tested=config)
    embed_changed = config.embed_model != saved.embed_model
    session = get_session()
    if (
        embed_changed
        and request.form.get("confirm") != "1"
        and has_chunks(session, teacher)
    ):
        return render_settings(form, confirm_embed=config)
    job = None
    if config != saved:
        teacher.ollama_url = config.url
        teacher.embed_model = config.embed_model
        teacher.write_model = config.write_model
        teacher.ollama_status = "unknown"
        if embed_changed:
            job = start_reembed(session, teacher)
    session.commit()
    if job:
        flash(
            f"Saved. Re-reading all sources with {config.embed_model}; "
            "progress shows on each subject's Sources page."
        )
    else:
        flash("Saved.")
    return redirect(url_for("settings.show"))


@bp.post("/ollama/check")
def check_ollama():
    if not FlaskForm().validate_on_submit():
        abort(400)
    teacher = current_teacher()
    config = config_for(teacher)
    health = run_check(config)
    record_status(teacher, health)
    get_session().commit()
    form = OllamaForm.from_config(config)
    return render_settings(form, result=health, tested=config)


def sites_home():
    return redirect(url_for("settings.show", _anchor="sites-title"))


@bp.post("/sites")
def add_site():
    teacher = current_teacher()
    form = SiteForm()
    if not form.validate_on_submit():
        return render_settings(
            OllamaForm.from_config(config_for(teacher)), site_form=form, status=400
        )
    session = get_session()
    session.add(AllowedSite(teacher_id=teacher.id, domain=form.domain.data))
    try:
        session.commit()
    except IntegrityError:
        # A parallel request added the same site after the duplicate check.
        session.rollback()
        form.domain.errors.append(f"{form.domain.data} is already on the list")
        return render_settings(
            OllamaForm.from_config(config_for(teacher)), site_form=form, status=400
        )
    return sites_home()


@bp.post("/sites/<int:site_id>/delete")
def remove_site(site_id: int):
    if not FlaskForm().validate_on_submit():
        abort(400)
    session = get_session()
    site = session.scalar(teacher_select(AllowedSite).where(AllowedSite.id == site_id))
    if site is None:
        abort(404)
    session.delete(site)
    session.commit()
    return sites_home()


@bp.post("/sites/open")
def open_mode():
    form = OpenModeForm()
    if not form.validate_on_submit():
        abort(400)
    current_teacher().allow_any_site = form.allow_any.data == "1"
    get_session().commit()
    return sites_home()


@bp.post("/web-search")
def web_search():
    form = WebSearchForm()
    if not form.validate_on_submit():
        abort(400)
    current_teacher().web_search_enabled = form.enabled.data == "1"
    get_session().commit()
    return redirect(url_for("settings.show", _anchor="web-title"))


@bp.post("/theme")
def theme():
    form = ThemeForm()
    if not form.validate_on_submit():
        abort(400)
    current_teacher().theme = form.theme.data
    get_session().commit()
    return back(form.next.data, url_for("settings.show"))


@bp.post("/sidebar")
def sidebar():
    form = SidebarForm()
    if not form.validate_on_submit():
        abort(400)
    current_teacher().sidebar_collapsed = form.collapsed.data == "1"
    get_session().commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return "", 204
    return back(form.next.data, url_for("subjects.index"))


@bp.post("/backups")
def back_up_now():
    if not FlaskForm().validate_on_submit():
        abort(400)
    if not backups_allowed():
        abort(403)
    if active_backup_job() is None:
        session = get_session()
        jobs.enqueue(session, current_teacher().id, "backup")
        session.commit()
    return redirect(url_for("settings.show", _anchor="backups-title"))


@bp.get("/backups/latest")
def download_backup():
    if not backups_allowed():
        abort(403)
    latest = latest_backup(current_app.extensions["chalkboard.settings"].backup_dir)
    if latest is None:
        abort(404)
    return send_file(
        Path(latest).resolve(),
        as_attachment=True,
        download_name=latest.name,
        mimetype="application/gzip",
    )


@bp.get("/my-data")
def my_data_status():
    return render_template("settings/_my_data.html", **my_data_context())


@bp.post("/my-data")
def export_my_data():
    if not FlaskForm().validate_on_submit():
        abort(400)
    session = get_session()
    # Serialises double clicks: the second request waits here, then sees the queued job.
    session.execute(
        select(Teacher.id)
        .where(Teacher.id == current_teacher().id)
        .with_for_update(key_share=True)
    )
    if not my_data_context()["export_active"]:
        jobs.enqueue(session, current_teacher().id, "export_data")
        session.commit()
    return redirect(url_for("settings.show", _anchor="backups-title"))


@bp.get("/my-data/download")
def download_my_data():
    settings = current_app.extensions["chalkboard.settings"]
    latest = my_data.latest_export(my_data.export_dir(settings, current_teacher().id))
    if latest is None:
        abort(404)
    return send_file(
        latest.resolve(),
        as_attachment=True,
        download_name=latest.name,
        mimetype="application/zip",
    )


def own_subject(subject_id: int | None) -> Subject:
    subject = get_session().scalar(
        teacher_select(Subject).where(Subject.id == subject_id)
    )
    if subject is None:
        abort(404)
    return subject


@bp.get("/delete/subject")
def confirm_delete_subject():
    subject = own_subject(request.args.get("subject_id", type=int))
    form = OllamaForm.from_config(config_for(current_teacher()))
    return render_settings(form, confirm_subject=subject)


@bp.post("/delete/subject/<int:subject_id>")
def delete_subject_route(subject_id: int):
    if not FlaskForm().validate_on_submit():
        abort(400)
    subject = own_subject(subject_id)
    name = subject.name
    delete_subject(get_session(), subject)
    flash(f"Deleted {name}.")
    return redirect(url_for("settings.show"))


@bp.post("/delete/everything")
def delete_everything_route():
    teacher = current_teacher()
    form = DeleteAllForm()
    if not form.validate_on_submit():
        return render_settings(
            OllamaForm.from_config(config_for(teacher)),
            delete_form=form,
            status=400,
        )
    delete_everything(get_session(), teacher)
    flash("Deleted all your data.")
    return redirect(url_for("settings.show"))


@bp.post("/delete/account")
def delete_account_route():
    teacher = current_teacher()
    form = DeleteAccountForm()
    if not form.validate_on_submit():
        return render_settings(
            OllamaForm.from_config(config_for(teacher)),
            account_form=form,
            status=400,
        )
    try:
        delete_account(get_session(), teacher)
    except OwnerHasTeachers:
        return render_settings(
            OllamaForm.from_config(config_for(teacher)),
            account_error=OWNER_MESSAGE,
            status=400,
        )
    browser_session.clear()
    flash("Your account was deleted.")
    return redirect(url_for("auth.login"))


def invites_home():
    return redirect(url_for("settings.show", _anchor="invites-title"))


def open_invite(invite_id: int) -> Invite:
    invite = get_session().get(Invite, invite_id)
    if invite is None or invite.accepted_at or invite.cancelled_at:
        abort(404)
    return invite


@bp.post("/invites", endpoint="send_invite")
def send_invite_route():
    if not FlaskForm().validate_on_submit():
        abort(400)
    teacher = require_owner()
    session = get_session()
    email = request.form.get("email", "")
    base_url = current_app.extensions["chalkboard.settings"].base_url
    try:
        invite = invites.send_invite(
            session, email, teacher, base_url, mail.deliver, datetime.now(UTC)
        )
    except (invites.InviteError, mail.MailError) as exc:
        session.rollback()
        return render_settings(
            OllamaForm.from_config(config_for(teacher)),
            invite_error=str(exc),
            invite_email=email,
            status=400,
        )
    session.commit()
    flash(f"Invite sent to {invite.email}.", "invite")
    return invites_home()


@bp.post("/invites/<int:invite_id>/resend", endpoint="resend_invite")
def resend_invite_route(invite_id: int):
    if not FlaskForm().validate_on_submit():
        abort(400)
    require_owner()
    session = get_session()
    invite = open_invite(invite_id)
    email = invite.email
    base_url = current_app.extensions["chalkboard.settings"].base_url
    try:
        invites.resend_invite(
            session, invite, base_url, mail.deliver, datetime.now(UTC)
        )
    except mail.MailError as exc:
        session.rollback()
        flash(str(exc), "invite")
        return invites_home()
    session.commit()
    flash(f"Invite sent again to {email}.", "invite")
    return invites_home()


@bp.post("/invites/<int:invite_id>/cancel", endpoint="cancel_invite")
def cancel_invite_route(invite_id: int):
    if not FlaskForm().validate_on_submit():
        abort(400)
    require_owner()
    session = get_session()
    invite = open_invite(invite_id)
    invites.cancel_invite(session, invite, datetime.now(UTC))
    session.commit()
    flash(f"Cancelled the invite to {invite.email}.", "invite")
    return invites_home()
