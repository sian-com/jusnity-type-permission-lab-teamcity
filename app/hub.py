"""教材用の最小のビルド受付サーバー（非公式・架空データ）。経路・名前・動きはすべて創作。

  1. エージェントが、自分の鍵で登録する（POST /fleet/register）。初めての名前は「承認待ち」になる
  2. 運用者がエージェントを承認する。承認されたエージェントは、登録し直してセッションを受け取る
  3. エージェントが、セッションで作業の結果（/fleet/results）とエラー報告（/fleet/errors）を送る
  4. 運用者が /api/ で結果と報告を読む。/public/ は、だれでも読める配布ページ

この main ブランチには、教材用に次の欠陥を意図的に残している。
  層1：許可リストを書いたのに、復元の部品が最初から持つ許可が残り、リストに無い型まで復元される。
  層2：承認前のエージェントにもセッションを発行し、受け口も、いまの承認を見ていない。
  層3：エラー報告に、決まった形ではなく、任意の型の並びを受け取っている。
  層4：root で動き、公開領域へ書き込める。エラー報告も公開領域の中に保存している。
"""
import hashlib
import hmac
import json
import logging
import os
import secrets
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

import messages
import parts
from messages import Environment, ErrorReport, StepResult, WorkResult
from store import connect, prepare
from wire import AllowTypes, Decoder, Refused

SERVICE, SEED = "jusnity-type-permission-lab", "type-permission-v1"
OPERATOR_TOKEN = os.environ["LAB_OPERATOR_TOKEN"]
PUBLIC_DIR, REPORT_DIR = Path(os.environ["PUBLIC_DIR"]), Path(os.environ["REPORT_DIR"])
NAME = r"^[a-z0-9][a-z0-9-]{1,39}$"
if len(OPERATOR_TOKEN) < 16:
    raise SystemExit("LAB_OPERATOR_TOKEN must be 16 characters or longer")

log = logging.getLogger("uvicorn.error")
prepare()
REPORT_DIR.mkdir(parents=True, exist_ok=True)

decoder = Decoder(messages.TYPES)
# 欠陥（層1）：受け取る型だけを並べた許可リストのつもりだが、部品が最初から持つ許可を消していない
decoder.add_permission(AllowTypes([WorkResult, StepResult, ErrorReport]))

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


class RegisterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: str = Field(pattern=NAME)


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def bearer(authorization: str | None) -> str | None:
    scheme, _, value = (authorization or "").partition(" ")
    return value.strip() or None if scheme.lower() == "bearer" else None


def plain(value):
    """復元したオブジェクトを、保存できる JSON の値にする。"""
    if is_dataclass(value):
        name = messages.NAMES.get(type(value)) or parts.NAMES[type(value)]
        return {"type": name, **{f.name: plain(getattr(value, f.name)) for f in fields(value)}}
    return [plain(v) for v in value] if isinstance(value, list) else value


# ---- 運用者 ----
def require_operator(authorization: str | None) -> None:
    token = bearer(authorization)
    if token is None:
        raise HTTPException(401, "authentication_required")
    if not hmac.compare_digest(token.encode(), OPERATOR_TOKEN.encode()):
        raise HTTPException(403, "forbidden")


@app.get("/ready")
def ready():
    with connect() as conn:
        conn.execute("SELECT 1 FROM agents LIMIT 1")
    return {"service": SERVICE, "seed": SEED}


@app.get("/api/agents")
def list_agents(authorization: str | None = Header(None)):
    require_operator(authorization)
    with connect() as conn:
        rows = conn.execute("SELECT name, approved FROM agents ORDER BY name").fetchall()
    return {"agents": [{"name": r["name"], "approved": bool(r["approved"])} for r in rows]}


@app.post("/api/agents/{name}/approval")
def set_approval(name: str, body: ApprovalIn, authorization: str | None = Header(None)):
    require_operator(authorization)
    with connect() as conn:
        if conn.execute("UPDATE agents SET approved = ? WHERE name = ?", (body.approved, name)).rowcount == 0:
            raise HTTPException(404, "not_found")
    return {"name": name, "approved": body.approved}


@app.get("/api/results/{result_id}")
def read_result(result_id: int, authorization: str | None = Header(None)):
    require_operator(authorization)
    with connect() as conn:
        row = conn.execute("SELECT * FROM results WHERE id = ?", (result_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "not_found")
    return {"id": row["id"], "agent": row["agent"], "result": json.loads(row["content"])}


@app.get("/api/reports")
def list_reports(authorization: str | None = Header(None)):
    require_operator(authorization)
    with connect() as conn:
        return {"reports": [dict(r) for r in conn.execute("SELECT id, agent FROM reports ORDER BY id")]}


@app.get("/api/reports/{report_id}")
def read_report(report_id: int, authorization: str | None = Header(None)):
    require_operator(authorization)
    path = REPORT_DIR / f"report-{report_id}.json"
    if not path.is_file():
        raise HTTPException(404, "not_found")
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/restored-parts")
def restored_parts(authorization: str | None = Header(None)):
    """観測用：部品の型が作られた記録。"""
    require_operator(authorization)
    with connect() as conn:
        return {"restored": [dict(r) for r in conn.execute("SELECT type, tag FROM restored_parts ORDER BY id")]}


# ---- エージェント ----
@app.post("/fleet/register")
def register(body: RegisterIn, authorization: str | None = Header(None)):
    key = bearer(authorization)
    if key is None or len(key) < 16:
        raise HTTPException(401, "agent_key_required")
    with connect() as conn:
        conn.execute("INSERT INTO agents (name, key_hash) VALUES (?, ?) ON CONFLICT (name) DO NOTHING", (body.agent, digest(key)))
        agent = conn.execute("SELECT key_hash, approved FROM agents WHERE name = ?", (body.agent,)).fetchone()
        if not hmac.compare_digest(agent["key_hash"], digest(key)):
            raise HTTPException(403, "agent_key_mismatch")
        # 欠陥（層2）：承認を待っているエージェントにも、セッションを発行している
        session = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO sessions (token_hash, agent) VALUES (?, ?)", (digest(session), body.agent))
    return {"agent": body.agent, "approved": bool(agent["approved"]), "session": session}


def require_agent(authorization: str | None) -> str:
    token = bearer(authorization)
    with connect() as conn:
        # 欠陥（層2）：セッションがあるかどうかだけを見て、いまの承認を見ていない
        row = conn.execute("SELECT agent FROM sessions WHERE token_hash = ?", (digest(token or ""),)).fetchone()
    if row is None:
        raise HTTPException(401, "session_required")
    return row["agent"]


def restore(payload):
    try:
        return decoder.decode(payload)
    except Refused as e:
        log.warning("refused a message: %s", e)
        raise HTTPException(422, "message_refused") from None


def text(value, limit: int = 80) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= limit


@app.post("/fleet/results", status_code=201)
def add_result(payload: Any = Body(), authorization: str | None = Header(None)):
    agent = require_agent(authorization)
    result = restore(payload)
    # 復元した後の形の確認。復元そのものは、この時点で終わっている
    if not (
        isinstance(result, WorkResult) and text(result.job) and result.status in ("success", "failure")
        and isinstance(result.environment, Environment) and text(result.environment.os) and text(result.environment.runtime)
        and isinstance(result.steps, list)
        and all(isinstance(s, StepResult) and text(s.name) and s.status in ("success", "failure") for s in result.steps)
    ):
        raise HTTPException(422, "result_shape")
    content = {
        "job": result.job,
        "status": result.status,
        "steps": [{"name": s.name, "status": s.status} for s in result.steps],
        "environment": {"os": result.environment.os, "runtime": result.environment.runtime},
    }
    with connect() as conn:
        result_id = conn.execute("INSERT INTO results (agent, content) VALUES (?, ?)", (agent, json.dumps(content))).lastrowid
    return {"id": result_id}


@app.post("/fleet/errors", status_code=201)
def add_error(payload: Any = Body(), authorization: str | None = Header(None)):
    agent = require_agent(authorization)
    # 欠陥（層3）：復元できたものなら何でも、エラー報告として保存している
    report = plain(restore(payload))
    with connect() as conn:
        report_id = conn.execute("INSERT INTO reports (agent) VALUES (?)", (agent,)).lastrowid
        content = json.dumps({"id": report_id, "agent": agent, "report": report})
        (REPORT_DIR / f"report-{report_id}.json").write_text(content, encoding="utf-8")
    return {"id": report_id}


# だれでも読める配布ページ
app.mount("/public", StaticFiles(directory=PUBLIC_DIR, html=True), name="public")
