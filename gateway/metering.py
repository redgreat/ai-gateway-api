import os
import re
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256


@dataclass(frozen=True)
class Rates:
    input: Decimal
    output: Decimal

    @classmethod
    def load(cls, prefix):
        values = [os.getenv(prefix + name) for name in ("INPUT_CNY_PER_M", "OUTPUT_CNY_PER_M")]
        if values == [None, None]:
            return None
        if not all(v and re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,8})?", v) for v in values):
            raise ValueError(f"Set both {prefix} prices to non-negative decimals")
        return cls(*(Decimal(v) for v in values))

    def snapshot(self):
        prices = f"{self.input}:{self.output}"
        return {
            "input_cny_per_m": str(self.input),
            "output_cny_per_m": str(self.output),
            "version": sha256(prices.encode()).hexdigest()[:16],
        }


def valid_count(value):
    return type(value) is int and 0 <= value < 10**15


def remember_usage(event, usage):
    if not isinstance(usage, dict):
        return
    # Retain numeric counters and breakdowns only. Never log arbitrary provider text.
    counts = {}
    for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
        if valid_count(usage.get(field)):
            counts[field] = usage[field]
    for field in ("prompt_tokens_details", "completion_tokens_details"):
        details = usage.get(field)
        if isinstance(details, dict):
            counts[field] = {k: v for k, v in details.items() if k.endswith("_tokens") and valid_count(v)}
    if counts:
        event.setdefault("usage", {}).update(counts)
        for field in ("prompt_tokens", "completion_tokens"):
            if field in counts:
                event[field] = counts[field]
        if "prompt_tokens" in event and "completion_tokens" in event:
            event["metering"] = "reported"


def price_event(event):
    if event["status"] != 200 and not event.get("interrupted"):
        event["cost_status"] = "not_charged"
        return
    if event.get("interrupted"):
        event["metering"] = "pending"
    rates = event.get("rates")
    if not rates or not ("prompt_tokens" in event or "completion_tokens" in event):
        event["cost_status"] = "pending"
        return
    with localcontext() as ctx:
        ctx.prec = 40
        amount = (
            event.get("prompt_tokens", 0) * Decimal(rates["input_cny_per_m"])
            + event.get("completion_tokens", 0) * Decimal(rates["output_cny_per_m"])
        ) / 1_000_000
        event["cost_cny"] = format(amount, "f")
    event["cost_status"] = "estimated" if event["metering"] == "reported" else "pending"


def summarize(rows):
    groups = {}
    with localcontext() as ctx:
        ctx.prec = 50
        for row in rows:
            group = groups.setdefault(
                (row.get("system"), row.get("module")),
                {
                    "system": row.get("system"),
                    "module": row.get("module"),
                    "calls": 0,
                    "pending": 0,
                    "not_charged": 0,
                    "estimated_cny": Decimal(0),
                    "pending_known_cny": Decimal(0),
                },
            )
            group["calls"] += 1
            status = row.get("cost_status", "pending")
            if status == "estimated":
                group["estimated_cny"] += Decimal(row["cost_cny"])
            elif status == "pending":
                group["pending"] += 1
                if "cost_cny" in row:
                    group["pending_known_cny"] += Decimal(row["cost_cny"])
            else:
                group["not_charged"] += 1
    for group in groups.values():
        for key in ("estimated_cny", "pending_known_cny"):
            group[key] = format(group[key], "f")
    return list(groups.values())
