"""Single-node admission control. Admission and trace reservation share a write transaction."""

import json
import re
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from math import ceil
from typing import TYPE_CHECKING, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from .contracts import MODEL_ALIAS, SYSTEM_CODE

if TYPE_CHECKING:
    from .storage import Store


BEIJING = timezone(timedelta(hours=8))
METRICS = {
    "default": {"rpm", "tokens"},
    "model": {"rpm", "tokens", "calls", "cost_cny"},
    "system": {"rpm", "tokens", "calls", "cost_cny"},
    "module": {"calls", "cost_cny"},
    "user": {"rpm", "cost_cny"},
}


def now():
    return datetime.now(BEIJING)


def bounds(at, window):
    start = at.replace(second=0, microsecond=0)
    if window == "minute":
        return start, start + timedelta(minutes=1)
    start = start.replace(minute=0)
    if window == "hour":
        return start, start + timedelta(hours=1)
    start = start.replace(hour=0)
    if window == "day":
        return start, start + timedelta(days=1)
    start = start.replace(day=1)
    return start, (start + timedelta(days=32)).replace(day=1)


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["default", "model", "system", "module", "user"]
    target: str = Field(default="", max_length=64)
    system: str = ""

    @model_validator(mode="after")
    def valid_target(self):
        if self.scope in ("module", "user"):
            if self.system != SYSTEM_CODE or not self.target:
                raise ValueError("Missing source")
        elif (
            self.system
            or self.target != {"default": "", "model": MODEL_ALIAS, "system": SYSTEM_CODE}[self.scope]
        ):
            raise ValueError("Unknown target")
        return self

    @property
    def identity(self):
        return self.scope, self.target, self.system


class Rule(Target):
    metric: Literal["rpm", "calls", "tokens", "cost_cny"]
    window: Literal["minute", "hour", "day", "month"]
    limit: StrictInt | str
    action: Literal["reject", "alert", "break"] = "reject"

    @model_validator(mode="after")
    def validate_rule(self):
        minute_only = self.metric == "rpm" or self.scope == "default"
        if self.metric not in METRICS[self.scope] or (minute_only and self.window != "minute"):
            raise ValueError("Unsupported metric or window")
        if self.action == "break" and (self.scope != "model" or self.metric not in ("calls", "cost_cny")):
            raise ValueError("Only model cost and call counts can trip the whole model")
        if self.metric == "cost_cny":
            if not re.fullmatch(r"[0-9]{1,16}(\.[0-9]{1,14})?", str(self.limit)) or Decimal(self.limit) <= 0:
                raise ValueError("Expected a positive decimal CNY amount")
            self.limit = str(self.limit)
        elif not isinstance(self.limit, int) or self.limit <= 0:
            raise ValueError("Expected a positive integer")
        return self


class Stop(Target):
    scope: Literal["system", "module", "user"]
    reason: str = Field(min_length=1, max_length=500)


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = MODEL_ALIAS
    system: str | None = None
    module: str | None = Field(default=None, pattern=r"^[a-z0-9_.-]{1,64}$")
    user: str | None = Field(default=None, min_length=1, max_length=64)
    key_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")

    @model_validator(mode="after")
    def valid_source(self):
        if self.model != MODEL_ALIAS or self.system not in (None, SYSTEM_CODE):
            raise ValueError("Unknown preview target")
        return self


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS policy_rules(
            id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, target TEXT, system TEXT,
            metric TEXT, window TEXT, threshold TEXT, action TEXT, version INTEGER DEFAULT 1,
            UNIQUE(scope, target, system, metric, window)
        );
        CREATE TABLE IF NOT EXISTS policy_stops(
            scope TEXT, target TEXT, system TEXT, reason TEXT, PRIMARY KEY(scope, target, system)
        );
        CREATE TABLE IF NOT EXISTS policy_audit(
            id INTEGER PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP, action TEXT, detail TEXT
        );
    """)
    db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='policy_usage'").fetchone():
        return
    db.execute("""
        CREATE TABLE policy_usage(
            id TEXT PRIMARY KEY, model TEXT, system TEXT, module TEXT, user TEXT, fingerprint TEXT,
            admitted INTEGER, settled INTEGER, tokens INTEGER, cost_cny TEXT
        )
    """)
    db.execute("CREATE INDEX policy_admitted ON policy_usage(admitted)")
    db.execute("CREATE INDEX policy_settled ON policy_usage(settled)")
    # Earlier releases stored completion timestamps only. Backfill once, excluding unattempted requests.
    db.execute("""
        INSERT INTO policy_usage
        SELECT id, json_extract(event,'$.model'), system, module, user, json_extract(event,'$.key_fingerprint'),
            unixepoch(created_at), unixepoch(created_at),
            coalesce(json_extract(event,'$.prompt_tokens'), 0) + coalesce(json_extract(event,'$.completion_tokens'), 0),
            json_extract(event,'$.cost_cny')
        FROM calls WHERE coalesce(json_array_length(event,'$.attempts'), 1) > 0
    """)


def rule_dict(row):
    result = dict(row)
    threshold = result.pop("threshold")
    result["limit"] = threshold if result["metric"] == "cost_cny" else int(threshold)
    return result


def check(db, rule, fingerprint, at):
    metric = rule["metric"]
    start, end = bounds(at, rule["window"])
    filters = {"fingerprint": fingerprint} if rule["scope"] == "default" else {rule["scope"]: rule["target"]}
    if rule["system"]:
        filters["system"] = rule["system"]
    stamp = "admitted" if metric in ("calls", "rpm") else "settled"
    predicate = " AND ".join(f"{key}=?" for key in filters)
    column = {"cost_cny": "cost_cny", "tokens": "tokens"}.get(metric, "count(*)")
    rows = db.execute(
        f"SELECT {column} FROM policy_usage WHERE {predicate} AND {stamp}>=? AND {stamp}<?",
        (*filters.values(), start.timestamp(), end.timestamp()),
    )
    with localcontext() as ctx:
        ctx.prec = 50
        if metric == "cost_cny":
            used = sum((Decimal(row[0]) for row in rows if row[0] is not None), Decimal(0))
        elif metric == "tokens":
            used = sum(row[0] for row in rows)
        else:
            used = rows.fetchone()[0]
        threshold = Decimal(rule["limit"])
        return dict(
            rule,
            used=format(used, "f") if metric == "cost_cny" else used,
            exceeded=used >= threshold,
            warning=used >= threshold * Decimal("0.8"),
            reset_at=end.isoformat(),
        )


def evaluate(db, event, at):
    params = (event["model"], event.get("system"), event.get("module"), event.get("user"))
    where = """(scope='model' AND target=?1) OR (scope='system' AND target=?2)
               OR (scope='module' AND system=?2 AND target=?3) OR (scope='user' AND system=?2 AND target=?4)"""
    stop = db.execute(f"SELECT * FROM policy_stops WHERE {where} LIMIT 1", params).fetchone()
    rules = db.execute(
        f"SELECT * FROM policy_rules WHERE scope='default' OR {where} ORDER BY id", params
    ).fetchall()
    covered = {(r["metric"], r["window"]) for r in rules if r["scope"] != "default"}
    fp = event.get("key_fingerprint")
    checks = []
    retry = 0
    for row in rules:
        if row["scope"] == "default":
            if (row["metric"], row["window"]) in covered:
                continue
            if not fp:
                raise HTTPException(400, "KEY_FINGERPRINT_REQUIRED")
        detail = check(db, rule_dict(row), fp, at)
        checks.append(detail)
        if detail["exceeded"] and detail["action"] != "alert":
            retry = max(retry, ceil((datetime.fromisoformat(detail["reset_at"]) - at).total_seconds()))
    return {
        "allowed": not stop and not retry,
        "checks": checks,
        "stop": dict(stop) if stop else None,
        "retry_after": retry,
    }


def effective_limits(checks):
    """A broader scope can have a larger limit but less headroom than a narrow one."""
    effective = {}
    with localcontext() as ctx:
        ctx.prec = 50
        for check_result in checks:
            if check_result["action"] == "alert":
                continue
            metric, window = check_result["metric"], check_result["window"]
            limit = check_result["limit"]
            remaining = max(Decimal(0), Decimal(limit) - Decimal(check_result["used"]))
            current = effective.setdefault(
                (metric, window),
                {
                    "metric": metric,
                    "window": window,
                    "limit": limit,
                    "remaining": remaining,
                },
            )
            if Decimal(limit) < Decimal(current["limit"]):
                current["limit"] = limit
            current["remaining"] = min(remaining, current["remaining"])
    for item in effective.values():
        remaining = item["remaining"]
        item["remaining"] = format(remaining, "f") if item["metric"] == "cost_cny" else int(remaining)
    return list(effective.values())


def admit(db, event):
    """Caller must hold the same BEGIN IMMEDIATE transaction as trace deduplication."""
    at = now()
    result = event["policy"] = evaluate(db, event, at)
    if result["stop"]:
        event["error"] = "CALLER_STOPPED"
        raise HTTPException(403, event["error"])
    if not result["allowed"]:
        event["error"] = "QUOTA_EXCEEDED"
        raise HTTPException(429, event["error"], headers={"Retry-After": str(result["retry_after"])})
    db.execute(
        """
        INSERT INTO policy_usage(id, model, system, module, user, fingerprint, admitted)
        VALUES(:request_id, :model, :system, :module, :user, :key_fingerprint, :admitted)
    """,
        event | {"admitted": int(at.timestamp())},
    )


def settle(db, event):
    if not event.get("attempts"):
        db.execute("DELETE FROM policy_usage WHERE id=?", (event["request_id"],))
        return
    tokens = event.get("prompt_tokens", 0) + event.get("completion_tokens", 0)
    db.execute(
        "UPDATE policy_usage SET settled=?, tokens=?, cost_cny=? WHERE id=?",
        (int(now().timestamp()), tokens, event.get("cost_cny"), event["request_id"]),
    )


def verify_source(db, target):
    if target.scope in ("module", "user"):
        cutoff = int((now() - timedelta(days=30)).timestamp()) if target.scope == "module" else 0
        found = db.execute(
            f"SELECT 1 FROM policy_usage WHERE system=? AND {target.scope}=? AND settled>=? LIMIT 1",
            (target.system, target.target, cutoff),
        ).fetchone()
        if not found:
            raise HTTPException(400, "UNKNOWN_POLICY_SOURCE")


def audit(db, action, detail):
    db.execute("INSERT INTO policy_audit(action, detail) VALUES(?,?)", (action, json.dumps(detail)))


def policy_router(store: Store):
    router = APIRouter(prefix="/policies")

    @contextmanager
    def transaction(write=True):
        with closing(store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def load(db, rule_id):
        row = db.execute("SELECT * FROM policy_rules WHERE id=?", (rule_id,)).fetchone()
        if not row:
            raise HTTPException(404, "POLICY_NOT_FOUND")
        return rule_dict(row)

    @router.get("")
    def listing():
        with transaction(False) as db:
            at = now()
            return [
                rule_dict(row) if row["scope"] == "default" else check(db, rule_dict(row), None, at)
                for row in db.execute("SELECT * FROM policy_rules ORDER BY id")
            ]

    @router.post("", status_code=201)
    def create(rule: Rule):
        with transaction() as db:
            verify_source(db, rule)
            cursor = db.execute(
                """
                INSERT INTO policy_rules(scope, target, system, metric, window, threshold, action)
                VALUES(:scope,:target,:system,:metric,:window,:limit,:action) ON CONFLICT DO NOTHING
            """,
                rule.model_dump() | {"limit": str(rule.limit)},
            )
            if not cursor.rowcount:
                raise HTTPException(409, "DUPLICATE_POLICY")
            result = load(db, cursor.lastrowid)
            audit(db, "create", result)
            return result

    @router.put("/{rule_id}")
    def update(rule_id: int, rule: Rule):
        with transaction() as db:
            before = load(db, rule_id)
            if any(before[k] != v for k, v in rule.model_dump(exclude={"limit", "action"}).items()):
                raise HTTPException(400, "POLICY_TARGET_IMMUTABLE")
            db.execute(
                "UPDATE policy_rules SET threshold=?, action=?, version=version+1 WHERE id=?",
                (str(rule.limit), rule.action, rule_id),
            )
            result = load(db, rule_id)
            audit(db, "update", {"before": before, "after": result})
            return result

    @router.delete("/{rule_id}")
    def delete(rule_id: int):
        with transaction() as db:
            before = load(db, rule_id)
            db.execute("DELETE FROM policy_rules WHERE id=?", (rule_id,))
            audit(db, "delete", before)
            return before

    @router.post("/preview")
    def preview(source: Preview):
        with transaction(False) as db:
            result = evaluate(db, source.model_dump(), now())
            result["effective"] = effective_limits(result["checks"])
            return result

    @router.get("/stops")
    def stops():
        with transaction(False) as db:
            return [dict(row) for row in db.execute("SELECT * FROM policy_stops ORDER BY rowid")]

    @router.post("/stop")
    def stop(command: Stop):
        if not command.reason.strip():
            raise HTTPException(400, "STOP_REASON_REQUIRED")
        with transaction() as db:
            verify_source(db, command)
            cursor = db.execute(
                "INSERT INTO policy_stops VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
                (*command.identity, command.reason),
            )
            if not cursor.rowcount:
                raise HTTPException(409, "ALREADY_STOPPED")
            audit(db, "stop", command.model_dump())
            return command.model_dump() | {"stopped": True}

    @router.post("/resume")
    def resume(command: Stop):
        if not command.reason.strip():
            raise HTTPException(400, "RESUME_REASON_REQUIRED")
        with transaction() as db:
            cursor = db.execute(
                "DELETE FROM policy_stops WHERE scope=? AND target=? AND system=?", command.identity
            )
            if not cursor.rowcount:
                raise HTTPException(404, "NOT_STOPPED")
            audit(db, "resume", command.model_dump())
            return command.model_dump() | {"stopped": False}

    @router.get("/audit")
    def changes(limit: int = Query(100, ge=1, le=500)):
        with transaction(False) as db:
            rows = db.execute("SELECT * FROM policy_audit ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(row, detail=json.loads(row["detail"])) for row in rows]

    return router
