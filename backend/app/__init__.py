import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask
from flask_cors import CORS

from .extensions import db

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def create_app(test_config=None):
    load_dotenv(PROJECT_ROOT / ".env")

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URL")
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    if test_config:
        app.config.update(test_config)

    if not app.config.get("SQLALCHEMY_DATABASE_URI"):
        raise RuntimeError("Set DATABASE_URL in the project .env file.")

    allowed_origins = [
        origin.strip()
        for origin in os.getenv(
            "FRONTEND_ORIGIN", "http://localhost:5173"
        ).split(",")
        if origin.strip()
    ]

    db.init_app(app)
    CORS(app, resources={r"/api/*": {"origins": allowed_origins}})

    from .routes import api

    app.register_blueprint(api)

    with app.app_context():
        db.create_all()
        from .services.runs import fail_interrupted_runs

        fail_interrupted_runs()
        from .services.role_master import seed_roles

        seed_roles()

    return app
