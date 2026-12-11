from datetime import timedelta

from flask import Flask
from flask_wtf import CSRFProtect

from chalkboard import (
    ai,
    auth,
    backup,  # noqa: F401  (registers the backup job)
    chapters,  # noqa: F401  (registers the generate_chapter job)
    chapters_page,
    cli,
    guide,
    health,
    jobs,
    legal,
    lessons,  # noqa: F401  (registers the split_chapter job)
    mail,
    my_data,  # noqa: F401  (registers the export_data job)
    overview,  # noqa: F401  (registers the generate_overview job)
    overview_page,
    reembed,  # noqa: F401  (registers the reembed_all job)
    reset_page,
    settings_page,
    shell,
    sources,
    sources_page,
    students,
    subjects,
    today_page,
    trivia,  # noqa: F401  (registers the trivia jobs)
)
from chalkboard.config import Settings
from chalkboard.db import init_db

csrf = CSRFProtect()


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or Settings()
    app = Flask(__name__)
    app.config["SECRET_KEY"] = settings.secret_key
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
    app.extensions["chalkboard.settings"] = settings
    app.extensions["chalkboard.mailer"] = lambda message: mail.send_mail(
        settings, message
    )
    app.config["MAX_CONTENT_LENGTH"] = (
        sources.MAX_REQUEST_BYTES
    )  # one 50 MB source file per request
    init_db(app, settings.database_url)
    ai.init_app(app)
    csrf.init_app(app)
    app.register_blueprint(health.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(reset_page.bp)
    app.register_blueprint(guide.bp)
    app.register_blueprint(legal.bp)
    app.register_blueprint(subjects.bp)
    app.register_blueprint(students.bp)
    app.register_blueprint(sources_page.bp)
    app.register_blueprint(overview_page.bp)
    app.register_blueprint(chapters_page.bp)
    app.register_blueprint(today_page.bp)
    app.register_blueprint(settings_page.bp)
    app.register_blueprint(jobs.bp)
    shell.init_shell(app)
    app.before_request(auth.require_sign_in)
    app.cli.add_command(cli.create_teacher)
    app.cli.add_command(cli.reset_password)
    app.cli.add_command(cli.set_owner)
    app.cli.add_command(cli.invite)
    app.cli.add_command(cli.worker)
    app.cli.add_command(cli.backup)
    app.cli.add_command(cli.restore)
    return app
