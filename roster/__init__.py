import os
import secrets
from datetime import date

import click
from flask import Flask, abort, redirect, render_template, request, session, url_for

from .models import CALENDARS, LEAVE_KINDS, SHIFTS, STATUS, WEEKDAYS, db


def database_url():
    url = os.getenv("DATABASE_URL", "sqlite:///roster.db")
    # Supabase and Render hand out postgres:// addresses; SQLAlchemy needs the driver name
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.getenv("SECRET_KEY") or secrets.token_hex(32),
        SQLALCHEMY_DATABASE_URI=database_url(),
        APP_USERNAME=os.getenv("APP_USERNAME", "manager"),
        APP_PASSWORD=os.getenv("APP_PASSWORD", ""),
        SESSION_COOKIE_SAMESITE="Lax",
    )
    app.config.update(config or {})
    if app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql"):
        # prepare_threshold=None: needed for Supabase's connection pooler
        app.config.setdefault("SQLALCHEMY_ENGINE_OPTIONS",
                              {"pool_pre_ping": True, "connect_args": {"prepare_threshold": None}})
    db.init_app(app)

    from .setup_routes import bp as setup_bp
    from .views import bp as main_bp
    app.register_blueprint(main_bp)
    app.register_blueprint(setup_bp)

    @app.before_request
    def guard():
        if request.endpoint == "static":
            return None
        session.setdefault("csrf", secrets.token_hex(16))
        if request.method == "POST" and not app.config.get("TESTING"):
            if not secrets.compare_digest(request.form.get("csrf", ""), session["csrf"]):
                abort(400, "This page expired. Go back, refresh and try again.")
        if app.config["APP_PASSWORD"] and not session.get("user") and request.endpoint not in ("main.login", "main.health"):
            return redirect(url_for("main.login"))
        return None

    @app.context_processor
    def helpers():
        return dict(CALENDARS=CALENDARS, SHIFTS=SHIFTS, STATUS=STATUS, WEEKDAYS=WEEKDAYS,
                    LEAVE_KINDS=LEAVE_KINDS, csrf=session.get("csrf", ""), today=date.today())

    @app.template_filter("nice")
    def nice(d):
        return f"{d:%a} {d.day} {d:%b}" if d else ""

    @app.errorhandler(400)
    @app.errorhandler(404)
    def problem(e):
        title = "Page not found" if e.code == 404 else "That did not work"
        return render_template("error.html", title=title, message=e.description), e.code

    @app.cli.command("init-demo")
    @click.option("--reset", is_flag=True, help="Delete everything first")
    def init_demo(reset):
        """Create tables, sample data and a January 2027 roster if the database is empty."""
        from .models import Employee
        from .service import load_demo
        db.create_all()
        if reset or not Employee.query.first():
            load_demo()
            print("Sample data and roster ready.")
        else:
            print("Database already has data, nothing changed.")

    return app
