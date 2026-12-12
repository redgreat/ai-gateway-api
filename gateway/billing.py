"""Single-account-per-channel, CNY monthly supplier reconciliation."""

import json
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .storage import Store

Money = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,15})(\.[0-9]{1,14})?$")]
Period = Annotated[str, Field(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")]
Channel = Literal["primary", "secondary"]


class BillLine(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    row_id: str = Field(min_length=1, max_length=160)
    upstream_request_id: str | None = Field(default=None, min_length=1, max_length=160)
    amount_cny: Money
    discount_cny: Money = "0"
    tax_cny: Money = "0"


class Statement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: Literal["CNY"]
    recharge_cny: Money = "0"
    lines: list[BillLine] = Field(max_length=10000)

    @model_validator(mode="after")
    def unique_lines(self):
        if len({line.row_id for line in self.lines}) != len(self.lines):
            raise ValueError("Duplicate row_id")
        return self

    def canonical(self):
        data = self.model_dump()
        data["lines"].sort(key=lambda line: line["row_id"])
        for item in [data, *data["lines"]]:
            for name, amount in item.items():
                if name.endswith("_cny"):
                    item[name] = amount.rstrip("0").rstrip(".") if "." in amount else amount
        return json.dumps(data, sort_keys=True, separators=(",", ":"))


class CloseBill(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    review_id: str = Field(min_length=64, max_length=64)
    reason: str | None = Field(default=None, min_length=1, max_length=500)


def monthly_calls(db, channel, period):
    rows = db.execute(
        """
        SELECT event FROM calls
        WHERE created_at >= datetime(? || '-01', '-8 hours')
          AND created_at < datetime(? || '-01', '+1 month', '-8 hours')
        ORDER BY id
    """,
        (period, period),
    )
    for row in rows:
        event = json.loads(row["event"])
        # Older gateway versions used the final channel only.
        for attempt in event.get("attempts", [event]):
            if attempt.get("channel") != channel:
                continue
            if event.get("channel") != channel or event.get("cost_status") == "not_charged":
                cost = "0"
            elif event.get("cost_status") == "estimated":
                cost = event["cost_cny"]
            else:
                cost = None
            yield event["request_id"], attempt.get("upstream_request_id"), cost


def reconcile(db, row):
    if row["settlement"]:
        return json.loads(row["settlement"])
    channel, period = row["channel"], row["period"]
    statement = json.loads(row["statement"])
    costs = {}
    provider = defaultdict(list)
    for request_id, upstream_id, cost in monthly_calls(db, channel, period):
        costs[request_id] = upstream_id, cost
        if upstream_id:
            provider[upstream_id].append(request_id)

    matched = defaultdict(Decimal)
    consumption = Decimal(0)
    unmatched = 0
    for line in statement["lines"]:
        amount = Decimal(line["amount_cny"])
        consumption += amount
        candidates = provider.get(line["upstream_request_id"], [])
        if len(candidates) == 1:
            line["request_id"] = candidates[0]
            matched[candidates[0]] += amount
        else:
            unmatched += 1
            line["request_id"] = None

    estimated = Decimal(0)
    calls = []
    needs_review = bool(unmatched)
    for request_id, (upstream_id, cost) in costs.items():
        billed = matched.get(request_id)
        if cost is None:
            status = "pending"
        else:
            expected = Decimal(cost)
            estimated += expected
            if billed is None:
                status = "unbilled" if expected else "not_charged"
            else:
                status = "matched" if billed == expected else "difference"
        if status not in ("matched", "not_charged"):
            needs_review = True
        calls.append(
            {
                "request_id": request_id,
                "upstream_request_id": upstream_id,
                "estimated_cny": cost,
                "billed_cny": format(billed, "f") if billed is not None else None,
                "status": status,
            }
        )

    report = dict(
        statement,
        channel=channel,
        period=period,
        imported_at=row["imported_at"],
        calls=calls,
        unmatched_lines=unmatched,
        consumption_cny=format(consumption, "f"),
        estimated_cny=format(estimated, "f"),
        difference_cny=format(consumption - estimated, "f"),
        status="pending" if needs_review else "aligned",
        settled_cny=None,
    )
    report["review_id"] = sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
    return report


def billing_router(store: Store):
    router = APIRouter(prefix="/billing")

    def process(channel, period, *, statement=None, close=None):
        with closing(store.connect()) as db, db, localcontext() as ctx:
            ctx.prec = 50
            writing = statement is not None or close is not None
            db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
            key = channel, period
            select = "SELECT * FROM bills WHERE channel=? AND period=?"
            row = db.execute(select, key).fetchone()
            if statement is not None:
                payload = statement.canonical()
                if not row or row["statement"] != payload:
                    if row and row["settlement"]:
                        raise HTTPException(409, "BILL_CLOSED")
                    db.execute(
                        """
                        INSERT INTO bills(channel,period,statement) VALUES(?,?,?)
                        ON CONFLICT(channel,period) DO UPDATE
                        SET statement=excluded.statement, imported_at=CURRENT_TIMESTAMP
                    """,
                        (*key, payload),
                    )
                    row = db.execute(select, key).fetchone()
            if not row:
                raise HTTPException(404, "BILL_NOT_FOUND")
            report = reconcile(db, row)
            if close is not None:
                if close.review_id != report["review_id"]:
                    raise HTTPException(409, "REVIEW_CHANGED")
                if report["status"] == "closed":
                    return report
                if report["status"] == "pending" and not close.reason:
                    raise HTTPException(409, "CONFIRMATION_REASON_REQUIRED")
                report.update(
                    status="closed",
                    settled_cny=report["consumption_cny"],
                    closed_at=datetime.now(UTC).isoformat(),
                    reason=close.reason,
                )
                db.execute(
                    "UPDATE bills SET settlement=? WHERE channel=? AND period=?", (json.dumps(report), *key)
                )
            return report

    @router.put("/{channel}/{period}")
    def import_bill(channel: Channel, period: Period, statement: Statement):
        return process(channel, period, statement=statement)

    @router.get("/{channel}/{period}")
    def detail(channel: Channel, period: Period):
        return process(channel, period)

    @router.post("/{channel}/{period}/close")
    def settle(channel: Channel, period: Period, close: CloseBill):
        return process(channel, period, close=close)

    @router.get("")
    def listing(channel: Channel | None = None, period: Period | None = None):
        with closing(store.connect()) as db, localcontext() as ctx:
            ctx.prec = 50
            db.execute("BEGIN")
            rows = db.execute(
                """
                SELECT * FROM bills WHERE (? IS NULL OR channel=?) AND (? IS NULL OR period=?)
                ORDER BY period DESC, channel
            """,
                (channel, channel, period, period),
            )
            return [
                {k: v for k, v in reconcile(db, row).items() if k not in ("lines", "calls")} for row in rows
            ]

    return router
