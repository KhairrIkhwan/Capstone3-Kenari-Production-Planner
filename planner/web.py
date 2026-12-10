"""Planner UI and authenticated API."""
import functools
import hmac
import os
import secrets
import time
from collections import OrderedDict
from datetime import timedelta
from threading import Lock

from flask import Flask, jsonify, render_template, request, send_file, session
from werkzeug.security import check_password_hash, generate_password_hash

from .coordinator import Coordinator
from .data import Factory, FactoryError
from .store import Store
from .validation import InvalidPlan


def create_app():
    app = Flask(__name__)
    app.config.update(SECRET_KEY=os.environ["SESSION_SECRET"], MAX_CONTENT_LENGTH=20_000,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "0") == "1",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=10))
    accounts = {}
    for name, variable in (("viewer", "VIEWER_PASSWORD"), ("planner", "PLANNER_PASSWORD"), ("admin", "ADMIN_PASSWORD")):
        if password := os.getenv(variable):
            accounts[name] = generate_password_hash(password, method="scrypt:16384:8:1")
    if not accounts:
        raise RuntimeError("Configure at least one planner login.")
    dummy_hash = generate_password_hash(secrets.token_urlsafe(32), method="scrypt:16384:8:1")
    practice = os.getenv("ALLOW_PRACTICE", "0") == "1"
    store = Store()
    factory = Factory()
    coordinator = Coordinator(factory, store)
    throttle = OrderedDict()
    throttle_lock = Lock()

    def auth(*roles):
        def decorate(func):
            @functools.wraps(func)
            def wrapped(*args, **kwargs):
                user = session.get("user")
                if user not in accounts:
                    return jsonify(error="Sign in to continue."), 401
                if roles and user not in roles:
                    return jsonify(error="This action requires planner or admin access."), 403
                if request.method != "GET" and not hmac.compare_digest(session.get("csrf", ""), request.headers.get("X-CSRF-Token", "-")):
                    return jsonify(error="Refresh the page and try again."), 403
                return func(*args, **kwargs)
            return wrapped
        return decorate

    def json_object():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise FactoryError("Send a JSON object.", 400)
        return body

    @app.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'self'; form-action 'self'; style-src 'self' 'unsafe-inline'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(FactoryError)
    def factory_error(error):
        return jsonify(error=str(error)), error.status

    @app.errorhandler(InvalidPlan)
    def plan_error(error):
        return jsonify(error=str(error)), 422

    @app.get("/")
    def home():
        return render_template("index.html", has_release=bool(os.getenv("RELEASE_ARCHIVE")))

    @app.get("/download")
    @auth()
    def release():
        archive = os.getenv("RELEASE_ARCHIVE")
        if not archive:
            return jsonify(error="No release download is configured."), 404
        return send_file(archive, as_attachment=True, download_name="factory-sim-completed.zip")

    @app.get("/healthz")
    def health():
        return jsonify(ok=coordinator.snapshot is not None and coordinator.error is None), 200 if coordinator.snapshot and not coordinator.error else 503

    @app.get("/api/session")
    def identity():
        user = session.get("user")
        if user not in accounts:
            return jsonify(user=None)
        return jsonify(user=user, csrf=session["csrf"], practice=practice and user == "admin")

    @app.post("/api/session")
    def login():
        data = json_object()
        user = data.get("user")
        password = data.get("password")
        if not isinstance(user, str) or not isinstance(password, str) or len(user) > 80 or len(password) > 500:
            return jsonify(error="Invalid username or password."), 401
        with throttle_lock:
            ip = request.remote_addr
            key = ip, user.casefold()
            now = time.monotonic()
            hits = [s for s in throttle.get(key, []) if now - s < 60]
            if len(hits) >= 10:
                return jsonify(error="Too many sign-in attempts. Try again in a minute."), 429
            if len(throttle) >= 1000:
                throttle.popitem(last=False)
            throttle[key] = hits + [now]
            throttle.move_to_end(key)
        valid = check_password_hash(accounts.get(user, dummy_hash), password)
        if user not in accounts or not valid:
            return jsonify(error="Invalid username or password."), 401
        session.clear()
        session.permanent = True
        session["user"] = user
        session["csrf"] = secrets.token_urlsafe(24)
        store.add_audit(user, "sign_in", None, {})
        return identity()

    @app.delete("/api/session")
    @auth()
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/dashboard")
    @auth()
    def dashboard():
        snapshot = coordinator.snapshot
        if not snapshot:
            return jsonify(error=coordinator.error or "Building the first plan…"), 503
        if request.args.get("since") == snapshot["token"]:
            return jsonify(unchanged=True, token=snapshot["token"], clock=snapshot["clock"], stale=coordinator.error)
        return jsonify(**snapshot, stale=coordinator.error, practice=practice and session["user"] == "admin")

    @app.post("/api/approve")
    @auth("planner", "admin")
    def approve():
        plan_id = json_object().get("plan_id")
        if type(plan_id) is not int:
            return jsonify(error="Select a plan version to approve."), 400
        return jsonify(result=coordinator.approve(plan_id, session["user"]))

    @app.post("/api/review")
    @auth("planner", "admin")
    def review():
        body = json_object()
        b = factory.request("/briefing")
        if body.get("revision") != b["revision"]:
            return jsonify(error="The inbox changed. Refresh and try again."), 409
        mid = body.get("message_id")
        decision = body.get("decision")
        if not isinstance(mid, str) or len(mid) > 40 or decision not in ("accepted", "dismissed"):
            return jsonify(error="Invalid review decision."), 400
        with coordinator.lock:
            latest = factory.request("/briefing")
            if latest["revision"] != b["revision"]:
                return jsonify(error="The inbox changed. Refresh and try again."), 409
            row = store.reviews(b["run_id"]).get(mid)
            if not row or not row["candidate"] or row["decision"]:
                return jsonify(error="This suggestion was already reviewed or expired."), 409
            if decision == "accepted" and latest["clock"]["plan_submitted_today"]:
                factory.request("/plan/withdraw", {}, revision=latest["revision"])
            if not store.review(b["run_id"], mid, decision, session["user"]):
                return jsonify(error="This suggestion was already reviewed or expired."), 409
            coordinator.wake.set()
        return jsonify(ok=True)

    @app.post("/api/practice")
    @auth("admin")
    def practice_action():
        if not practice:
            return jsonify(error="Practice controls are disabled."), 403
        body = json_object()
        action = body.get("action")
        with coordinator.lock:
            b = factory.request("/briefing")
            if body.get("revision") != b["revision"]:
                return jsonify(error="The factory state changed. Refresh and try again."), 409
            day = b["day"]
            if action == "reset":
                name = body.get("scenario")
                if name not in ("practice1.json", "practice2.json", "holdout.json"):
                    return jsonify(error="Choose an available demo scenario."), 400
                result = factory.request("/reset", {"scenario": name})
            elif action == "skip":
                result = factory.request("/clock/skip", {})
            elif action == "clock":
                mode, seconds, paused = body.get("mode"), body.get("seconds"), body.get("paused")
                if mode not in ("manual", "auto") or type(seconds) is not int or not 2 <= seconds <= 86400 or type(paused) is not bool:
                    return jsonify(error="Choose a valid clock mode and interval."), 400
                result = factory.request("/clock", {"mode": mode, "day_seconds": seconds, "paused": paused})
            elif action in ("breakdown", "rush", "delay", "message"):
                if b["finished"]:
                    return jsonify(error="Choose a new scenario before injecting events."), 409
                if action == "breakdown":
                    event = dict(type="breakdown", station="S2", loss={str(day): 480, str(day + 1): 480},
                                 message=dict(text="S2 reflow has stopped. Estimated repair is 2 working days.", **{"from": "Maintenance"}, channel="Practice"))
                elif action == "rush":
                    oid = "R-" + secrets.token_hex(3).upper()
                    event = dict(type="new_order", order=dict(id=oid, product="SA700", qty=180, due=min(b["last_day"], day + 2), penalty=1200, rush=True),
                                 message=dict(text=f"Sales: rush order {oid}, 180 SA700 units due Day {min(b['last_day'], day + 2)}.",
                                              **{"from": "Sales desk"}, channel="Practice"))
                elif action == "delay":
                    event = dict(type="supplier_delay", supplier="KLTRADE", arr_from=day, arr_to=day + 5, delay_days=2,
                                 message=dict(text=f"KL Trade shipments Day {day}–{day + 5} pushed by 2 working days.",
                                              **{"from": "Purchasing inbox"}, channel="Practice"))
                else:
                    user_text = body.get("message")
                    if not isinstance(user_text, str) or not 1 <= len(user_text.strip()) <= 1500:
                        return jsonify(error="Enter a message up to 1,500 characters."), 400
                    event = dict(type="message", message=dict(text=user_text.strip(), **{"from": "Planner demo"}, channel="Practice"))
                result = factory.request("/inject", event)
            else:
                return jsonify(error="Unknown practice action."), 400
            store.add_audit(session["user"], "practice_" + action, b["run_id"], {"day": day})
            coordinator.wake.set()
        return jsonify(result=result)

    return app
