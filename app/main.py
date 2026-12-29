"""HTTP layer: authentication, access rights, input limits and JSON endpoints."""

# No "from __future__ import annotations" here: FastAPI must be able to read the annotations
# that are defined inside create_app().

import json
import sqlite3
from contextlib import asynccontextmanager
from statistics import median
from typing import Annotated

from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import audit, auth, db, documents, guard, ingestion, reports, workflow
from .ai import assistant, evidence
from .auth import User
from .rules_config import DetectionConfig
from .service import Service
from .settings import ROOT, Settings, load_settings

COOKIE = "sentinel_session"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
SAMPLES = {"transactions": "transactions.csv", "customers": "customers.csv",
           "live_demo_transactions": "scenarios/live_demo_transactions.csv",
           "live_demo_customers": "scenarios/live_demo_customers.csv",
           "invalid_rows": "scenarios/invalid_rows.csv",
           "sample_invoice": "scenarios/sample_invoice.pdf"}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(_Body):
    username: str = Field(max_length=40)
    password: str = Field(max_length=200)


class Decision(_Body):
    action: str = Field(max_length=40)
    rationale: str = Field(max_length=2000)


class ConfigChange(_Body):
    config: dict
    comment: str = Field(min_length=5, max_length=300)


class Reset(_Body):
    load_demo: bool = True


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    service = Service(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.generated_password = service.start()
        yield

    app = FastAPI(title="Sentinel AML V2", version="2.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service
    app.add_middleware(TrustedHostMiddleware,
                       allowed_hosts=["localhost", "127.0.0.1", "testserver", settings.host])

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in ("GET", "HEAD"):
            length = request.headers.get("content-length", "")
            if not length.isdigit():
                return JSONResponse({"detail": "Content-Length is required."}, 411)
            if int(length) > settings.max_upload_bytes + 64 * 1024:
                return JSONResponse({"detail": "The file is too large (5 MB maximum)."}, 413)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
        return response

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        first = exc.errors()[0]
        return JSONResponse({"detail": f"{'.'.join(map(str, first['loc'][1:]))}: {first['msg']}"}, 422)

    # -- dependencies ---------------------------------------------------------------
    def connection():
        conn = service.connect()
        try:
            yield conn
        finally:
            conn.close()

    Conn = Annotated[sqlite3.Connection, Depends(connection)]

    def allow(permission: str, write: bool = False):
        """Require a session with this permission, plus the CSRF token for writes."""
        def check(conn: Conn, sentinel_session: Annotated[str | None, Cookie()] = None,
                  x_csrf_token: Annotated[str | None, Header()] = None) -> User:
            user = auth.session_user(conn, sentinel_session)
            if user is None:
                raise HTTPException(401, "Please sign in.")
            if write and not (x_csrf_token and auth.hmac.compare_digest(x_csrf_token.encode(), user.csrf.encode())):
                raise HTTPException(403, "The security token is missing or invalid. Reload the page.")
            if not user.can(permission):
                raise HTTPException(403, f"The role '{user.role}' does not allow this action.")
            return user
        return Depends(check)

    def get_alert(conn: sqlite3.Connection, alert_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT a.*, c.name FROM alerts a JOIN customers c USING(customer_id) WHERE a.id=?",
                           (alert_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Unknown alert.")
        return row

    def read_upload(upload: UploadFile, extension: str) -> bytes:
        if not (upload.filename or "").lower().endswith(extension):
            raise HTTPException(415, f"Choose a {extension} file.")
        content = upload.file.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, "The file is too large (5 MB maximum).")
        return content

    # -- session --------------------------------------------------------------------
    def me(user: User, csrf: str) -> dict:
        problem = settings.ai_problem()
        return {"username": user.username, "display_name": user.display_name, "role": user.role,
                "permissions": sorted(auth.PERMISSIONS[user.role]), "csrf": csrf,
                "ai": {"provider": settings.ai_provider, "model": settings.ai_model if settings.uses_llm else None,
                       "ready": settings.uses_llm and problem is None, "problem": problem}}

    @app.post("/api/login")
    def login(body: Login, response: Response, conn: Conn):
        name = body.username.strip().lower()
        if service.limiter.blocked(name):
            raise HTTPException(429, "Too many attempts. Try again in five minutes.")
        user = auth.check_password(conn, name, body.password)
        known = name if name in {u[0] for u in auth.DEMO_USERS} else "unknown"
        if user is None:
            service.limiter.fail(name)
            with db.write(conn):
                audit.record(conn, known, "human", "login_failed", "session")
            raise HTTPException(401, "Wrong user name or password.")
        service.limiter.clear(name)
        with db.write(conn):
            token, csrf = auth.open_session(conn, user, settings.session_hours)
            audit.record(conn, user.username, "human", "login", "session")
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=settings.session_hours * 3600)
        return me(user, csrf)

    @app.post("/api/logout")
    def logout(response: Response, conn: Conn, user: User = allow("read", write=True),
               sentinel_session: Annotated[str | None, Cookie()] = None):
        auth.close_session(conn, sentinel_session or "")
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/me")
    def who(user: User = allow("read")):
        return me(user, user.csrf)

    # -- dashboard ------------------------------------------------------------------
    @app.get("/api/dashboard")
    def dashboard(conn: Conn, user: User = allow("read")):
        config, _ = service.config(conn)
        alerts = conn.execute("SELECT * FROM alerts").fetchall()
        flagged = {t for a in alerts for t in json.loads(a["txn_ids_json"])}
        weeks: dict[str, dict] = {}
        for row in conn.execute("SELECT transaction_id, amount, currency, "
                                "date(booked_at,'weekday 0','-6 days') AS week FROM transactions ORDER BY week"):
            w = weeks.setdefault(row["week"], {"week": row["week"], "transactions": 0, "flagged": 0, "volume_eur": 0.0})
            w["transactions"] += 1
            w["flagged"] += row["transaction_id"] in flagged
            w["volume_eur"] += row["amount"] * config.fx_to_eur.get(row["currency"], 0)
        delays = [r[0] for r in conn.execute(
            "SELECT (julianday(MIN(d.created_at))-julianday(a.created_at))*1440 FROM alerts a "
            "JOIN decisions d ON d.alert_id=a.id GROUP BY a.id")]
        count = lambda key, value: sum(a[key] == value for a in alerts)  # noqa: E731
        return {
            "transactions": conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0],
            "customers": conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0],
            "alerts": len(alerts), "flagged_transactions": len(flagged),
            "by_category": {c: count("category", c) for c in ("High", "Medium", "Low")},
            "by_status": {s: count("status", s) for s in workflow.STATUSES},
            "human_escalation_recommended": sum(
                a["escalation_reasons_json"] != "[]" and a["status"] not in ("Escalated", "Closed", "Pending closure")
                for a in alerts),
            "median_minutes_to_first_decision": round(median(delays), 1) if delays else None,
            "decided_alerts": len(delays),
            "weeks": [{**w, "volume_eur": round(w["volume_eur"])} for w in weeks.values()]}

    @app.get("/api/alerts")
    def list_alerts(conn: Conn, user: User = allow("read")):
        return [service.alert_row(r) for r in conn.execute(
            "SELECT a.*, c.name FROM alerts a JOIN customers c USING(customer_id) ORDER BY a.score DESC, a.id")]

    @app.get("/api/alerts/{alert_id}")
    def alert_detail(alert_id: str, conn: Conn, user: User = allow("read")):
        row = get_alert(conn, alert_id)
        report = reports.build(conn, alert_id)
        analysis = conn.execute("SELECT * FROM analyses WHERE alert_id=? ORDER BY id DESC LIMIT 1", (alert_id,)).fetchone()
        config, _ = service.config(conn)
        current = None
        if analysis:

            stale = evidence.digest(evidence.build(conn, row, config.fx_to_eur)) != analysis["evidence_sha256"]
            current = {"origin": analysis["origin"], "provider": analysis["provider"], "model": analysis["model"],
                       "created_at": analysis["created_at"], "requested_by": analysis["requested_by"],
                       "evidence_sha256": analysis["evidence_sha256"], "stale": stale,
                       "output": json.loads(analysis["output_json"]),
                       "validation": json.loads(analysis["validation_json"])}
        timeline = [{"at": e["at"], "actor": e["actor"], "actor_type": e["actor_type"], "action": e["action"],
                     "detail": json.loads(e["detail_json"])}
                    for e in conn.execute("SELECT * FROM audit_log WHERE entity=? AND at>=? ORDER BY id",
                                          (alert_id, row["created_at"]))]
        flags = {d["filename"]: json.loads(d["flags_json"]) for d in conn.execute(
            "SELECT filename, flags_json FROM documents WHERE alert_id=?", (alert_id,))}
        return {**service.alert_row(row), "customer_profile": report["customer"], "risk_score": report["risk_score"],
                "indicators": report["indicators"], "missing_information": report["missing_information"],
                "transactions": [{**t, "text_flags": guard.scan(t["description"])} for t in report["transactions"]],
                "documents": [{**d, "text_flags": flags.get(d["filename"], [])} for d in report["documents"]],
                "decisions": report["decisions"], "analysis": current, "timeline": timeline,
                "available_actions": [{"action": a, "label": workflow.ACTIONS[a]}
                                      for a in workflow.available(conn, row, user)]}

    # -- investigation --------------------------------------------------------------
    @app.post("/api/alerts/{alert_id}/analyse")
    def analyse(alert_id: str, conn: Conn, user: User = allow("analyse", write=True)):
        get_alert(conn, alert_id)
        config, _ = service.config(conn)
        assistant.analyse(conn, alert_id, settings, config.fx_to_eur, user.username, settings.uses_llm)
        return {"ok": True}

    @app.post("/api/alerts/{alert_id}/decisions")
    def decide(alert_id: str, body: Decision, conn: Conn, user: User = allow("decide", write=True)):
        get_alert(conn, alert_id)
        config, _ = service.config(conn)
        try:
            with db.write(conn):
                return workflow.decide(conn, user, alert_id, body.action, body.rationale, config)
        except workflow.DecisionRefused as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/alerts/{alert_id}/documents")
    def attach(alert_id: str, conn: Conn, file: Annotated[UploadFile, File()],
               user: User = allow("ingest", write=True)):
        get_alert(conn, alert_id)
        content = read_upload(file, ".pdf")
        try:
            text, pages = documents.extract_pdf(content)
        except documents.DocumentRejected as exc:
            raise HTTPException(422, str(exc)) from None
        flags, name = guard.scan(text), ingestion.safe_filename(file.filename)
        sha = ingestion.hashlib.sha256(content).hexdigest()
        with db.write(conn):
            if conn.execute("SELECT COUNT(*) FROM documents WHERE alert_id=?", (alert_id,)).fetchone()[0] >= 5:
                raise HTTPException(409, "An alert can hold five documents at most.")
            conn.execute("INSERT INTO documents(alert_id,filename,sha256,pages,text,flags_json,uploaded_by,created_at)"
                         " VALUES(?,?,?,?,?,?,?,?)",
                         (alert_id, name, sha, pages, text, json.dumps(flags), user.username, audit.now()))
            audit.record(conn, user.username, "human", "document_attached", alert_id,
                         {"filename": name, "sha256": sha, "pages": pages, "text_flags": flags})
        return {"pages": pages, "characters": len(text), "text_flags": flags}

    @app.get("/api/alerts/{alert_id}/report")
    def report(alert_id: str, conn: Conn, format: str = "html", user: User = allow("read")):
        get_alert(conn, alert_id)
        if format not in ("html", "pdf", "json"):
            raise HTTPException(422, "Format must be html, pdf or json.")
        data = reports.build(conn, alert_id)
        with db.write(conn):
            audit.record(conn, user.username, "human", "report_exported", alert_id, {"format": format})
        if format == "html":
            return HTMLResponse(reports.to_html(data))
        name = f"attachment; filename={alert_id}_report.{format}"
        if format == "pdf":
            return Response(reports.to_pdf(data), media_type="application/pdf", headers={"Content-Disposition": name})
        return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                        headers={"Content-Disposition": name})

    @app.get("/api/export/alerts.csv")
    def export_alerts(conn: Conn, user: User = allow("read")):
        columns = ["id", "customer_id", "customer", "pattern", "amount_eur", "category", "score", "status",
                   "evidence_status", "window_start", "window_end"]
        lines = [",".join(columns)] + [",".join(reports.csv_cell(row[c]) for c in columns)
                                       for row in list_alerts(conn, user)]
        with db.write(conn):
            audit.record(conn, user.username, "human", "alerts_exported", "alerts", {"rows": len(lines) - 1})
        return Response("\ufeff" + "\r\n".join(lines), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=sentinel_alerts.csv"})

    # -- ingestion ------------------------------------------------------------------
    @app.post("/api/ingest/transactions")
    def ingest(conn: Conn, tasks: BackgroundTasks, file: Annotated[UploadFile, File()], commit: bool = False,
               user: User = allow("ingest", write=True)):
        """commit=false only validates. commit=true stores the valid rows and runs detection."""
        content = read_upload(file, ".csv")
        config, _ = service.config(conn)

        def check():
            return ingestion.validate_transactions(conn, content, file.filename, set(config.fx_to_eur),
                                                   settings.max_upload_rows)
        try:
            if not commit:
                return {**check().public(), "committed": False}
            with db.write(conn):   # validated again inside the write lock: no duplicate can slip in
                result = check()
                if not result.rows:
                    raise ingestion.FileRejected("There is no valid row to import.")
                batch = ingestion.import_transactions(conn, result, user.username)
                audit.record(conn, user.username, "human", "transactions_imported", f"batch-{batch}",
                             {"filename": result.filename, "sha256": result.sha256, "accepted": len(result.rows),
                              "rejected": len(result.rejected_lines)})
        except ingestion.FileRejected as exc:
            raise HTTPException(422, str(exc)) from None
        detection = service.run_detection(conn, user.username)
        if settings.ai_auto_analyse and settings.uses_llm and settings.ai_problem() is None:
            tasks.add_task(service.auto_analyse, detection["created"] + detection["refreshed"], user.username)
        return {**result.public(), "committed": True, "detection": detection}

    @app.post("/api/ingest/customers")
    def ingest_customers(conn: Conn, file: Annotated[UploadFile, File()], user: User = allow("ingest", write=True)):
        content = read_upload(file, ".csv")
        try:
            with db.write(conn):
                result = ingestion.import_customers(conn, content, settings.max_upload_rows)
                audit.record(conn, user.username, "human", "profiles_imported", "customers",
                             {"imported": result["imported"], "rejected": result["rejected"]})
        except ingestion.FileRejected as exc:
            raise HTTPException(422, str(exc)) from None
        has_data = conn.execute("SELECT 1 FROM transactions LIMIT 1").fetchone()
        return {**result, "detection": service.run_detection(conn, user.username) if has_data else None}

    @app.get("/api/ingest/batches")
    def batches(conn: Conn, user: User = allow("read")):
        return [dict(r) for r in conn.execute("SELECT id,filename,sha256,uploaded_by,created_at,rows_total,"
                                              "rows_accepted,rows_rejected FROM batches ORDER BY id DESC LIMIT 50")]

    @app.get("/api/samples/{name}")
    def sample(name: str, user: User = allow("read")):
        if name not in SAMPLES:
            raise HTTPException(404, "Unknown sample.")
        path = settings.data_dir / SAMPLES[name]
        return FileResponse(path, filename=path.name)

    @app.post("/api/detection/run")
    def run_detection(conn: Conn, user: User = allow("ingest", write=True)):
        return service.run_detection(conn, user.username)

    # -- configuration, audit, reset ------------------------------------------------
    @app.get("/api/config")
    def read_config(conn: Conn, user: User = allow("read")):
        config, version = service.config(conn)
        history = [dict(r) for r in conn.execute(
            "SELECT version,changed_by,comment,created_at FROM config_versions ORDER BY version DESC LIMIT 20")]
        return {"config": config.model_dump(), "version": version, "history": history,
                "defaults": service.default_config.model_dump()}

    @app.put("/api/config")
    def change_config(body: ConfigChange, conn: Conn, user: User = allow("configure", write=True)):
        try:
            new = DetectionConfig.model_validate(body.config)
        except ValidationError as exc:
            first = exc.errors()[0]
            raise HTTPException(422, f"{'.'.join(map(str, first['loc']))}: {first['msg']}") from None
        old, _ = service.config(conn)
        if new == old:
            raise HTTPException(409, "Nothing was changed.")

        def flat(node, prefix=""):
            return {k: v for key, value in node.items() for k, v in (
                flat(value, f"{prefix}{key}.").items() if isinstance(value, dict) else [(prefix + key, value)])}
        before, after = flat(old.model_dump()), flat(new.model_dump())
        changes = {k: {"from": before.get(k), "to": after.get(k)} for k in sorted(before | after)
                   if before.get(k) != after.get(k)}
        with db.write(conn):
            version = service.save_config(conn, new, user.username, body.comment)
            audit.record(conn, user.username, "human", "config_changed", "config",
                         {"version": version, "comment": body.comment, "changes": changes})
        return {"version": version, "changes": changes}

    @app.get("/api/audit")
    def read_audit(conn: Conn, limit: int = 300, user: User = allow("read")):
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 2000)),))
        return {"integrity": audit.verify(conn), "entries": [
            {"id": r["id"], "at": r["at"], "actor": r["actor"], "actor_type": r["actor_type"], "action": r["action"],
             "entity": r["entity"], "detail": json.loads(r["detail_json"]), "hash": r["hash"]} for r in rows]}

    @app.post("/api/reset")
    def reset(body: Reset, conn: Conn, user: User = allow("reset", write=True)):
        service.reset(conn, user.username, body.load_demo)
        return {"ok": True}

    # -- pages ----------------------------------------------------------------------
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.get("/")
    def index():
        return FileResponse(ROOT / "static" / "index.html")

    return app
