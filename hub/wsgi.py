"""Serve the client and the standalone API on the Hub's existing listener."""

from pathlib import Path

from flask import Flask, abort, request, send_from_directory
from werkzeug.middleware.dispatcher import DispatcherMiddleware

from api.app import create_app as create_api

CLIENT = Path(__file__).resolve().parent / "client" / "dist"
PAGES = (
    "/", "/setup", "/live", "/tracks", "/recordings", "/metronome", "/bluetooth", "/practice",
    "/settings", "/settings/devices", "/settings/controls", "/settings/general",
    "/settings/calibration", "/settings/system",
)


def create_app(client_dir=CLIENT):
    web = Flask(__name__, static_folder=None)

    @web.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if request.endpoint != "asset" or response.status_code >= 400:
            response.headers["Cache-Control"] = "no-store"
        return response

    def index():
        if not (client_dir / "index.html").is_file():
            abort(503, "The Hub interface isn’t available. Run the installer again or check the Hub service.")
        return send_from_directory(client_dir, "index.html")

    for page in PAGES:
        web.add_url_rule(page, "index", index)

    @web.get("/assets/<path:name>")
    def asset(name):
        return send_from_directory(client_dir / "assets", name, max_age=31536000)

    web.wsgi_app = DispatcherMiddleware(web.wsgi_app, {"/api": create_api()})
    return web
