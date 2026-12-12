import re
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

MODEL_ALIAS = "crm-summary"
SYSTEM_CODE = "crm"


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class StreamOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    include_usage: StrictBool = False


class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    messages: list[Message] = Field(min_length=1)
    stream: StrictBool = False
    stream_options: StreamOptions | None = None


def source(request: Request):
    headers = request.headers
    names = ("system", "module", "user", "trace-id")
    fields = {name: headers.get("x-gw-" + name) for name in names}
    keys = [k for k in headers if k.startswith("x-gw-")]
    if (
        any(k[5:] not in names or len(headers.getlist(k)) != 1 for k in keys)
        or sum(len(k) + len(headers[k]) for k in keys) > 4096
        or any(v is not None and not 1 <= len(v) <= 64 for v in fields.values())
    ):
        raise HTTPException(400, "SOURCE_FORMAT_INVALID")
    if fields["system"] is not None:
        if fields["system"] != SYSTEM_CODE:
            raise HTTPException(403, "SOURCE_SYSTEM_MISMATCH")
        if not fields["module"] or not fields["user"]:
            raise HTTPException(400, "SOURCE_FIELD_REQUIRED")
    if fields["module"] and not re.fullmatch(r"[a-z0-9_.-]+", fields["module"]):
        raise HTTPException(400, "SOURCE_FORMAT_INVALID")
    return fields
