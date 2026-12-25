import os
import threading

from flask import Flask, jsonify, request, send_from_directory

from . import db as dbmod
from . import sources_usgs
from . import sources_emsc
from . import sources_geofon
from . import world_quakes
from . import world_faults
from . import quake_brief
from . import node_simulator
from .simulator import Simulator, run_forever
from .ws import register_ws, broadcast
from .routes import auth_routes, situation, warning, stations, analysis, compare, admin, world, nodes

# The page runs only its own js/ files and Leaflet: text that slips into the page as HTML cannot run as script.
# Leaflet by its full path, because unpkg.com serves every npm package.
CSP = "; ".join((
    "default-src 'self'",
    "script-src 'self' https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
    "style-src 'self' 'unsafe-inline' https://unpkg.com https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' https: data:",
    "connect-src 'self' ws: wss:",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
))

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")

_stop_event = threading.Event()


class _StripPrefix:
    """Serves the app under /enviro as well as at /. The public address is bkksmartstreet.com/enviro/ (also framed
    by BKK's Earthquake page), and Cloudflare Tunnel passes the /enviro prefix on instead of stripping it."""

    def __init__(self, app, prefix):
        self.app, self.prefix = app, prefix

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == self.prefix:
            # /enviro without the slash: the page loads css/ and js/ by relative paths, which only resolve under /enviro/
            query = environ.get("QUERY_STRING", "")
            start_response("301 Moved Permanently", [("Location", self.prefix + "/" + (f"?{query}" if query else ""))])
            return [b""]
        if path.startswith(self.prefix + "/"):
            environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + self.prefix
            environ["PATH_INFO"] = path[len(self.prefix):] or "/"
        return self.app(environ, start_response)


def create_app():
    dbmod.init_db()

    app = Flask(__name__, static_folder=None)
    simulator = Simulator(broadcast_fn=broadcast)
    app.config["SIMULATOR"] = simulator

    app.register_blueprint(auth_routes.bp)
    app.register_blueprint(situation.bp)
    app.register_blueprint(warning.bp)
    app.register_blueprint(stations.bp)
    app.register_blueprint(analysis.bp)
    app.register_blueprint(compare.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(world.bp)
    app.register_blueprint(nodes.bp)

    @app.before_request
    def _json_body_must_be_object():
        # Route code reads a JSON body as a dict; a list or number would crash it
        if not request.is_json:
            return None
        try:
            body = request.get_json(silent=True)
        except RecursionError:  # nested too deep to parse
            return jsonify({"error": "invalid_body"}), 400
        if not isinstance(body, (dict, type(None))):
            return jsonify({"error": "invalid_body"}), 400

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        return response

    register_ws(app, lambda: app.config["SIMULATOR"])
    app.wsgi_app = _StripPrefix(app.wsgi_app, "/enviro")

    @app.get("/")
    def index():
        return send_from_directory(FRONTEND_DIR, "index.html")

    # The page's styles and scripts (frontend/css, frontend/js). no-cache, like the page itself: Cloudflare would
    # otherwise keep an old .js for hours after a change.
    @app.get("/css/<path:name>")
    def frontend_css(name):
        return send_from_directory(os.path.join(FRONTEND_DIR, "css"), name, max_age=0)

    @app.get("/js/<path:name>")
    def frontend_js(name):
        return send_from_directory(os.path.join(FRONTEND_DIR, "js"), name, max_age=0)

    @app.get("/health")
    def health():
        return {"ok": True}

    sim_thread = threading.Thread(target=run_forever, args=(simulator, _stop_event), daemon=True)
    sim_thread.start()

    usgs_thread = threading.Thread(target=sources_usgs.run_forever, args=(_stop_event,), daemon=True)
    usgs_thread.start()

    emsc_thread = threading.Thread(target=sources_emsc.run_forever, args=(_stop_event,), daemon=True)
    emsc_thread.start()

    geofon_thread = threading.Thread(target=sources_geofon.run_forever, args=(_stop_event,), daemon=True)
    geofon_thread.start()

    world_quakes_thread = threading.Thread(target=world_quakes.run_forever, args=(_stop_event,), daemon=True)
    world_quakes_thread.start()

    # AI earthquake brief ("AI วิเคราะห์แผ่นดินไหว" tab), rewritten from world_quakes' data
    threading.Thread(target=quake_brief.run_forever, args=(_stop_event,), daemon=True).start()

    # The 7 simulated real-shaped nodes on the "สถานีตรวจวัด" page (see
    # node_simulator.py + db.SIMULATED_REAL_NODES) -- apply_fn is passed in
    # rather than imported by node_simulator.py itself, to avoid a
    # routes -> app -> routes import cycle.
    node_sim_thread = threading.Thread(
        target=node_simulator.run_forever, args=(_stop_event, nodes.apply_node_telemetry), daemon=True,
    )
    node_sim_thread.start()

    world_faults.ensure_built_async()

    return app
