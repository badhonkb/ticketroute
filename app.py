"""Local Ticket Desk server. Launch with python -m uvicorn app:app."""
from contextlib import asynccontextmanager, contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, UUID4

from helpdesk_predict import TicketRouter

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
COOKIE = "ticketdesk_session"
WORKSPACE_COOKIE = "ticketroute_demo_workspace"
SESSION_SECONDS = 12 * 60 * 60
STATUS_NAMES = {"review": "Needs review", "assigned": "Assigned", "progress": "In progress", "resolved": "Resolved"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('employee', 'agent')),
    salt BLOB NOT NULL,
    password_hash BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES accounts(id),
    subject TEXT NOT NULL,
    description TEXT NOT NULL,
    suggested TEXT NOT NULL,
    confidence REAL NOT NULL,
    review_reason TEXT,
    model_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('review', 'assigned', 'progress', 'resolved')),
    route TEXT NOT NULL CHECK (route IN ('auto', 'review')),
    queue TEXT NOT NULL DEFAULT '',
    opened_at INTEGER NOT NULL,
    resolved_at INTEGER,
    resolution TEXT NOT NULL DEFAULT '',
    overrides INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    request_key TEXT,
    UNIQUE (owner_id, request_key)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    actor TEXT NOT NULL,
    title TEXT NOT NULL,
    at INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tickets_owner ON tickets(owner_id);
CREATE INDEX IF NOT EXISTS idx_events_ticket ON events(ticket_id);
"""


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Credentials(Payload):
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class Registration(Credentials):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=8, max_length=128)


class NewTicket(Payload):
    subject: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=2000)
    requestId: UUID4


class TicketUpdate(Payload):
    queue: str = Field(max_length=80)
    status: Literal["review", "assigned", "progress", "resolved"]
    note: str = Field(default="", max_length=1200)
    revision: int = Field(ge=1)


def millis():
    return time.time_ns() // 1_000_000


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db, account_id, previous_token):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
    if previous_token:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(previous_token),))
    db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token_hash(token), account_id, now + SESSION_SECONDS))
    return token


@contextmanager
def database(path, *, write=False):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def add_event(db, ticket_id, actor, title, at, note=""):
    db.execute("INSERT INTO events (ticket_id, actor, title, at, note) VALUES (?, ?, ?, ?, ?)",
               (ticket_id, actor, title, at, note))


def add_ticket(db, account, subject, description, prediction, at, ticket_id=None, request_key=None):
    assigned = prediction["assigned_queue"] or ""
    status, route = ("assigned", "auto") if assigned else ("review", "review")
    cursor = db.execute(
        """INSERT INTO tickets (id, owner_id, subject, description, suggested, confidence,
           review_reason, model_version, status, route, queue, opened_at, request_key)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (ticket_id, account["id"], subject, description, prediction["suggested_queue"],
         prediction["confidence"], prediction["review_reason"], prediction["model_version"],
         status, route, assigned, at, request_key),
    )
    ticket_id = cursor.lastrowid
    add_event(db, ticket_id, account["name"], "Ticket submitted", at)
    reason = "Assigned to " + assigned if assigned else "Sent to manual review"
    add_event(db, ticket_id, "ML routing", reason, at)
    return ticket_id


def change_ticket(db, row, actor, queue, status, note, at):
    changed_queue = queue != row["queue"]
    changed_status = status != row["status"]
    if not (changed_queue or changed_status or note):
        raise HTTPException(422, "Change the queue or status, or add an update.")
    if status == "resolved" and row["status"] != "resolved" and not note:
        raise HTTPException(422, "Add a resolution note for the requester.")
    changes = []
    if changed_queue:
        changes.append("Assigned to " + queue if queue else "Queue cleared")
    if changed_status:
        changes.append("Moved to " + STATUS_NAMES[status])
    resolved_at = (row["resolved_at"] or at) if status == "resolved" else None
    resolution = (note or row["resolution"]) if status == "resolved" else ""
    override = int(changed_queue and bool(queue) and queue != row["suggested"])
    db.execute(
        """UPDATE tickets SET queue = ?, status = ?, resolved_at = ?, resolution = ?,
           overrides = overrides + ?, revision = revision + 1 WHERE id = ?""",
        (queue, status, resolved_at, resolution, override, row["id"]),
    )
    add_event(db, row["id"], actor, " · ".join(changes) or "Requester update", at, note)


def init_database(path, router):
    path.parent.mkdir(parents=True, exist_ok=True)
    with database(path) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
    with database(path, write=True) as db:
        if db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            return
        demo = json.loads((WEB / "demo-data.json").read_text(encoding="utf-8"))
        for index, account in enumerate(demo["accounts"], 1):
            salt = secrets.token_bytes(16)
            db.execute("INSERT INTO accounts (id, email, name, role, salt, password_hash) VALUES (?, ?, ?, ?, ?, ?)",
                       (index, account["email"], account["name"], account["role"], salt,
                        password_hash(demo["password"], salt)))
        now = millis()
        for seed in demo["tickets"]:
            account = {"id": seed["owner"] + 1, "name": demo["accounts"][seed["owner"]]["name"]}
            subject, description = seed["subject"], seed["description"]
            prediction = router.predict(subject, description)
            opened = now - int(seed["hours"] * 3_600_000)
            ticket_id = add_ticket(db, account, subject, description, prediction, opened, seed["id"])
            row = db.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            if row["queue"] != seed["queue"] or row["status"] != seed["status"] or seed.get("note"):
                change_ticket(db, row, "Support Agent", seed["queue"], seed["status"],
                              seed.get("note", ""), opened + (now - opened) // 2)


def current_user(db, request):
    token = request.cookies.get(COOKIE)
    if token:
        user = db.execute(
            """SELECT a.id, a.email, a.name, a.role FROM accounts a
               JOIN sessions s ON s.account_id = a.id WHERE s.token_hash = ? AND s.expires > ?""",
            (token_hash(token), int(time.time())),
        ).fetchone()
        if user is not None:
            return dict(user)
    raise HTTPException(401, "Sign in to continue.")


def require_role(user, role):
    if user["role"] != role:
        raise HTTPException(403, "Your account cannot perform this action.")


def valid_origin(request, public_origin=""):
    origin = request.headers.get("origin")
    expected = public_origin or f"{request.url.scheme}://{request.headers.get('host')}"
    if origin and origin != expected:
        raise HTTPException(403, "This request must come from TicketRoute.")


def ticket_view(row, actor, events):
    result = {
        "id": row["id"], "requester": row["requester"], "subject": row["subject"],
        "description": row["description"], "status": row["status"], "queue": row["queue"],
        "openedAt": row["opened_at"], "resolvedAt": row["resolved_at"],
        "resolution": row["resolution"], "events": events,
    }
    if actor["role"] == "agent":
        result.update(suggested=row["suggested"], confidence=row["confidence"],
                      reviewReason=row["review_reason"], modelVersion=row["model_version"],
                      route=row["route"], overrides=row["overrides"], revision=row["revision"])
    return result


def list_visible(db, user, ticket_id=None):
    clauses, params = [], []
    if user["role"] == "employee":
        clauses.append("t.owner_id = ?")
        params.append(user["id"])
    if ticket_id is not None:
        clauses.append("t.id = ?")
        params.append(ticket_id)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    join = " FROM tickets t JOIN accounts a ON t.owner_id = a.id"
    rows = db.execute("SELECT t.*, a.name AS requester" + join + where + " ORDER BY t.id DESC", params).fetchall()
    if not rows:
        return []
    activity = {row["id"]: [] for row in rows}
    for event in db.execute(
        """SELECT e.ticket_id, e.actor, e.title, e.at, e.note FROM events e
           JOIN tickets t ON t.id = e.ticket_id""" + where + " ORDER BY e.id", params,
    ):
        activity[event["ticket_id"]].append({
            "actor": event["actor"], "title": event["title"], "at": event["at"], "note": event["note"],
        })
    return [ticket_view(row, user, activity[row["id"]]) for row in rows]


def routing_analytics(db):
    summary = db.execute(
        """SELECT COUNT(*) AS total,
                  COUNT(CASE WHEN status != 'resolved' THEN 1 END) AS open,
                  COUNT(CASE WHEN status = 'resolved' THEN 1 END) AS resolved,
                  COUNT(CASE WHEN status = 'review' THEN 1 END) AS awaiting_review,
                  COUNT(CASE WHEN route = 'auto' THEN 1 END) AS auto_assigned,
                  COUNT(CASE WHEN route = 'review' THEN 1 END) AS manual_review,
                  COUNT(CASE WHEN overrides > 0 THEN 1 END) AS overridden,
                  AVG(CASE WHEN route = 'auto' THEN confidence END) AS mean_auto_confidence,
                  AVG(CASE WHEN route = 'review' THEN confidence END) AS mean_review_confidence,
                  AVG(CASE WHEN status = 'resolved'
                           THEN (resolved_at - opened_at) / 3600000.0 END) AS mean_resolution_hours
           FROM tickets"""
    ).fetchone()
    queues = db.execute(
        """SELECT COALESCE(NULLIF(queue, ''), 'Unassigned') AS name,
                  COUNT(*) AS total,
                  COUNT(CASE WHEN status != 'resolved' THEN 1 END) AS open,
                  COUNT(CASE WHEN status = 'resolved' THEN 1 END) AS resolved
           FROM tickets
           GROUP BY COALESCE(NULLIF(queue, ''), 'Unassigned')
           ORDER BY total DESC, name"""
    )
    review_reasons = db.execute(
        """SELECT COALESCE(review_reason, 'other') AS reason, COUNT(*) AS total
           FROM tickets WHERE route = 'review'
           GROUP BY COALESCE(review_reason, 'other')
           ORDER BY total DESC, reason"""
    )
    return {"summary": dict(summary), "queues": [dict(row) for row in queues],
            "review_reasons": [dict(row) for row in review_reasons]}


def create_app(db_path=None):
    path = Path(db_path or os.environ.get("TICKET_DESK_DB", ROOT / "data" / "ticket_desk.sqlite3"))
    hosted_demo = os.environ.get("TICKETROUTE_HOSTED_DEMO") == "1"
    public_origin = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    workspace_root = path.parent / "workspaces"

    def workspace_path(request):
        key = request.cookies.get(WORKSPACE_COOKIE, "")
        if re.fullmatch(r"[a-f0-9]{48}", key):
            candidate = workspace_root / f"{key}.sqlite3"
            if candidate.is_file():
                return candidate
        return None

    def request_path(request):
        active = workspace_path(request) if hosted_demo else path
        if active is None:
            raise HTTPException(401, "Sign in to continue.")
        return active

    def secure_cookie(request):
        return public_origin.startswith("https://") or request.url.scheme == "https"

    def create_workspace():
        active = workspace_root / f"{secrets.token_hex(24)}.sqlite3"
        with database(path) as template, database(active) as workspace:
            template.backup(workspace)
        return active

    def set_session_cookies(request, response, active, token):
        secure = secure_cookie(request)
        if hosted_demo:
            response.set_cookie(WORKSPACE_COOKIE, active.stem, max_age=SESSION_SECONDS,
                                httponly=True, secure=secure, samesite="strict")
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS,
                            httponly=True, secure=secure, samesite="strict")

    @asynccontextmanager
    async def lifespan(application):
        router = TicketRouter(ROOT)
        application.state.router = router
        init_database(path, router)
        if hosted_demo:
            workspace_root.mkdir(parents=True, exist_ok=True)
        yield

    application = FastAPI(title="TicketRoute", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    application.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @application.middleware("http")
    async def response_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @application.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        details = []
        for item in error.errors():
            field = str(item["loc"][-1]).replace("_", " ").capitalize()
            details.append(f"{field}: {item['msg']}")
        return JSONResponse({"detail": " ".join(details)}, status_code=422)

    @application.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    @application.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    @application.post("/api/accounts", status_code=201)
    def register(payload: Registration, request: Request, response: Response):
        valid_origin(request, public_origin)
        email = payload.email.lower()
        active = workspace_path(request) if hosted_demo else path
        if active is None:
            with database(path) as db:
                if db.execute("SELECT 1 FROM accounts WHERE email = ?", (email,)).fetchone():
                    raise HTTPException(409, "This email already has an account. Sign in to continue.")
            active = create_workspace()

        salt = secrets.token_bytes(16)
        hashed = password_hash(payload.password, salt)
        with database(active, write=True) as db:
            account = db.execute(
                """INSERT INTO accounts (email, name, role, salt, password_hash)
                   VALUES (?, ?, 'employee', ?, ?) ON CONFLICT(email) DO NOTHING""",
                (email, payload.name, salt, hashed),
            )
            if account.rowcount == 0:
                raise HTTPException(409, "This email already has an account. Sign in to continue.")
            token = start_session(db, account.lastrowid, request.cookies.get(COOKIE))
        set_session_cookies(request, response, active, token)
        return {"email": email, "name": payload.name, "role": "employee"}

    @application.post("/api/session")
    def login(payload: Credentials, request: Request, response: Response):
        valid_origin(request, public_origin)
        active = workspace_path(request) if hosted_demo else path
        with database(active or path) as db:
            user = db.execute("SELECT * FROM accounts WHERE email = ?", (payload.email,)).fetchone()
        actual = password_hash(payload.password, user["salt"] if user is not None else b"ticketdesk-dummy")
        if user is None or not hmac.compare_digest(user["password_hash"], actual):
            raise HTTPException(401, "Email or password is incorrect.")
        if active is None:
            active = create_workspace()
        with database(active, write=True) as db:
            token = start_session(db, user["id"], request.cookies.get(COOKIE))
        set_session_cookies(request, response, active, token)
        return {field: user[field] for field in ("email", "name", "role")}

    @application.get("/api/session")
    def get_session(request: Request):
        with database(request_path(request)) as db:
            user = current_user(db, request)
            return {field: user[field] for field in ("email", "name", "role")}

    @application.delete("/api/session", status_code=204)
    def logout(request: Request):
        valid_origin(request, public_origin)
        active = workspace_path(request) if hosted_demo else path
        token = request.cookies.get(COOKIE)
        if token and active is not None:
            with database(active, write=True) as db:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, httponly=True, samesite="strict", secure=secure_cookie(request))
        return response

    @application.get("/api/tickets")
    def tickets(request: Request):
        with database(request_path(request)) as db:
            db.execute("BEGIN")
            return list_visible(db, current_user(db, request))

    @application.get("/api/analytics")
    def analytics(request: Request):
        with database(request_path(request)) as db:
            db.execute("BEGIN")
            require_role(current_user(db, request), "agent")
            return routing_analytics(db)

    @application.get("/api/tickets/{ticket_id}")
    def ticket(request: Request, ticket_id: int):
        with database(request_path(request)) as db:
            db.execute("BEGIN")
            rows = list_visible(db, current_user(db, request), ticket_id)
            if not rows:
                raise HTTPException(404, "Ticket not found.")
            return rows[0]

    @application.post("/api/tickets", status_code=201)
    def create_ticket(request: Request, payload: NewTicket, response: Response):
        valid_origin(request, public_origin)
        active = request_path(request)
        with database(active) as db:
            user = current_user(db, request)
            require_role(user, "employee")
        prediction = request.app.state.router.predict(payload.subject, payload.description)
        with database(active, write=True) as db:
            user = current_user(db, request)
            require_role(user, "employee")
            request_key = str(payload.requestId)
            existing = db.execute("SELECT id, subject, description FROM tickets WHERE owner_id = ? AND request_key = ?",
                                  (user["id"], request_key)).fetchone()
            if existing is not None:
                if existing["subject"] != payload.subject or existing["description"] != payload.description:
                    raise HTTPException(409, "Start a new request to submit different ticket text.")
                response.status_code = 200
                return list_visible(db, user, existing["id"])[0]
            ticket_id = add_ticket(db, user, payload.subject, payload.description, prediction, millis(), request_key=request_key)
            return list_visible(db, user, ticket_id)[0]

    @application.patch("/api/tickets/{ticket_id}")
    def update_ticket(request: Request, ticket_id: int, payload: TicketUpdate):
        valid_origin(request, public_origin)
        with database(request_path(request), write=True) as db:
            user = current_user(db, request)
            require_role(user, "agent")
            queues = request.app.state.router.config["category_to_queue"].values()
            if (payload.status == "review" and payload.queue) or (payload.status != "review" and payload.queue not in queues):
                raise HTTPException(422, "Choose a valid queue for the selected status.")
            row = db.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "Ticket not found.")
            if row["revision"] != payload.revision:
                raise HTTPException(409, "The ticket changed. Reloaded the latest version. Review it before saving.")
            change_ticket(db, row, user["name"], payload.queue, payload.status, payload.note, millis())
            return list_visible(db, user, ticket_id)[0]

    return application


app = create_app()
