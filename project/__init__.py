import os
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate

db = SQLAlchemy()
migrate = Migrate()


def load_env_file(env_path):
    """Simple, zero-dependency .env loader."""
    if os.path.exists(env_path):
        with open(env_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, val = line.split('=', 1)
                key = key.strip()
                val = val.strip().strip("'\"")
                if key and key not in os.environ:
                    os.environ[key] = val


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)

    # Configure paths and load environment variables from .env
    basedir = os.path.abspath(os.path.dirname(__file__))
    env_file = os.path.join(basedir, "../.env")
    load_env_file(env_file)

    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or "dev-secret-key"
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(basedir, "../instance/local.db")
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["UPLOAD_FOLDER"] = os.path.join(app.instance_path, "uploads")
    app.config["DOCUMENTS_FOLDER"] = os.path.join(basedir, "documents")
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024  # 32 MB PDF limit

    if test_config:
        app.config.update(test_config)

    # Initialize extensions (render_as_batch=True required for SQLite schema alterations)
    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)

    # Ensure instance and upload folders exist
    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # Register Blueprints
    from project.auth import auth_bp
    app.register_blueprint(auth_bp)

    from project.main.routes import main_bp
    app.register_blueprint(main_bp)

    # Global context processor for auth state
    from project.auth.utils import get_current_user, is_authenticated

    @app.context_processor
    def inject_auth():
        return {
            'current_user': get_current_user(),
            'is_authenticated': is_authenticated(),
        }

    # Import models so Alembic detects them automatically
    with app.app_context():
        from project.main import models  # noqa: F401

    return app
