"""Flask application factory."""
from __future__ import annotations

import logging
from typing import Optional

from flask import Flask

from .config import Config
from .models import db


def create_app(config: Optional[Config] = None) -> Flask:
    cfg = config or Config.from_env()

    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(cfg)

    # SQLAlchemy expects this exact key
    app.config["SQLALCHEMY_DATABASE_URI"] = cfg.DATABASE_URL

    # Stash the validated Config object so blueprints can read it
    app.cfg = cfg  # type: ignore[attr-defined]

    logging.basicConfig(
        level=logging.INFO if cfg.FLASK_ENV != "production" else logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    db.init_app(app)

    from .routes import register_routes
    register_routes(app)

    return app
