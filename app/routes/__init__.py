"""Route registration."""
from flask import Flask

from .segments import bp as segments_bp


def register_routes(app: Flask) -> None:
    app.register_blueprint(segments_bp)
