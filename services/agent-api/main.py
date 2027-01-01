import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import psycopg
import redis
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

app = FastAPI()

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ["REDIS_URL"]
MCP_URL = os.environ.get("MCP_URL", "http://mcp-tools:8001/mcp")
MCP_API_KEY = os.environ.get("MCP_API_KEY", "")
JWT_SECRET = os.environ.get("JWT_SECRET", "dev-only-change-me")
JWT_ALGO = "HS256"
RATE_LIMIT_PER_MIN = 20

r = redis.Redis.from_url(REDIS_URL, decode_responses=True)


def get_db():
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        yield conn


def canonical_payload_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def get_current_user(authorization: str = Header(...)) -> str:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        decoded = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        return decoded["sub"]
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")


def enforce_rate_limit(user_id: str) -> None:
    window = int(time.time() // 60)
    key = f"rl:{user_id}:{window}"
    count = r.incr(key)
    if count == 1:
        r.expire(key, 65)
    if count > RATE_LIMIT_PER_MIN:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")


async def call_mcp_tool(tool_name: str, arguments: dict, user_oauth_token: str) -> dict:
    headers = {
        "Authorization": f"Bearer {user_oauth_token}",
        "Content-Type": "application/json",
    }
    if MCP_API_KEY:
        headers["X-MCP-API-Key"] = MCP_API_KEY
    rpc_body = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(MCP_URL, json=rpc_body, headers=headers)
        if resp.status_code != 200:
            raise HTTPException(status_code=502, detail="MCP tool server error")
        return resp.json().get("result", {})


class DevTokenIn(BaseModel):
    email: str


class TaskIn(BaseModel):
    url: str
    requires_approval: bool = True


class EmailDraftTaskIn(BaseModel):
    to: str
    subject: str
    body: str


class ApproveIn(BaseModel):
    payload_hash: str


@app.post("/v1/auth/dev-token")
def issue_dev_token(body: DevTokenIn, conn=Depends(get_db)):
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO users (email, password_hash)
            VALUES (%s, 'dev-no-password')
            ON CONFLICT (email) DO UPDATE SET email = EXCLUDED.email
            RETURNING id
            """,
            (body.email,),
        )
        user_id = str(cur.fetchone()[0])

    token = jwt.encode(
        {
            "sub": user_id,
            "exp": datetime.now(timezone.utc) + timedelta(hours=12),
        },
        JWT_SECRET,
        algorithm=JWT_ALGO,
    )
    return {"access_token": token, "token_type": "bearer", "user_id": user_id}


@app.post("/v1/tasks")
def create_task(
    body: TaskIn,
    user_id: str = Depends(get_current_user),
    conn=Depends(get_db),
):
    enforce_rate_limit(user_id)

    task_id = str(uuid.uuid4())
    status = "awaiting_approval" if body.requires_approval else "queued"
    action_payload = {"action": "navigate", "url": body.url}
    payload_hash = canonical_payload_hash(action_payload)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO tasks (id, user_id, goal, status)
            VALUES (%s, %s, %s, %s)
            """,
            (task_id, user_id, f"Browse {body.url}", status),
        )

        approval_id = None
        if body.requires_approval:
            approval_id = str(uuid.uuid4())
            expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
            cur.execute(
                """
                INSERT INTO approvals
                    (id, task_id, user_id, action_type, payload_json, payload_hash, expires_at)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
                """,
                (
                    approval_id,
                    task_id,
                    user_id,
                    "browser_navigate",
                    json.dumps(action_payload),
                    payload_hash,
                    expires_at,
                ),
            )

        cur.execute(
            """
            INSERT INTO audit_logs (user_id, task_id, event_type, metadata_json)
            VALUES (%s, %s, %s, %s::jsonb)
            """,
            (user_id, task_id, "task_created", json.dumps({"status": status})),
        )

    if not body.requires_approval:
        r.rpush("agent:tasks", json.dumps({"task_id": task_id, "url": body.url}))

    return {
        "task_id": task_id,
        "status": status,
        "approval_id": approval_id,
        "payload_hash": payload_hash if approval_id else None,
        "stream_url": f"/v1/tasks/{task_id}/stream",
    }


@app.post("/v1/tasks/email-draft")
async def create_email_draft_task(
    body: EmailDraftTaskIn,
    user_id: str = Depends(get_current_user),
    conn=Depends(get_db),
):
    enforce_rate_limit(user_id)
    task_id = str(uuid.uuid4())

    mcp_res = await call_mcp_tool(
        "prepare_email_draft",
        {"to": body.to, "subject": body.subject, "body": body.body},
        user_oauth_token="scoped-user-oauth-placeholder",
    )
    payload_json = mcp_res["payload"]
    payload_hash = mcp_res["payload_hash"]
    action_type = mcp_res.get("action_type", "email_send")

    approval_id = str(uuid.uuid4())
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO tasks (id, user_id, goal, status)
            VALUES (%s, %s, %s, 'awaiting_approval')
            """,
            (task_id, user_id, f"Send email to {body.to}"),
        )
        cur.execute(
            """
            INSERT INTO approvals
                (id, task_id, user_id, action_type, payload_json, payload_hash, expires_at)
            VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
            """,
            (
                approval_id,
                task_id,
                user_id,
                action_type,
                json.dumps(payload_json),
                payload_hash,
                expires_at,
            ),
        )
        cur.execute(
            """
            INSERT INTO audit_logs (user_id, task_id, event_type, metadata_json)
            VALUES (%s, %s, 'approval_requested', %s::jsonb)
            """,
            (user_id, task_id, json.dumps({"approval_id": approval_id, "action_type": action_type})),
        )

    event_payload = {
        "event": "approval_required",
        "data": {
            "approval_id": approval_id,
            "action_type": action_type,
            "payload_json": payload_json,
            "payload_hash": payload_hash,
        },
        "ts": int(time.time()),
    }
    r.publish(f"task:{task_id}:events", json.dumps(event_payload))

    return {
        "task_id": task_id,
        "status": "awaiting_approval",
        "approval_id": approval_id,
        "action_type": action_type,
        "payload_json": payload_json,
        "payload_hash": payload_hash,
        "stream_url": f"/v1/tasks/{task_id}/stream",
    }


@app.get("/v1/tasks/{task_id}")
def get_task(
    task_id: str,
    user_id: str = Depends(get_current_user),
    conn=Depends(get_db),
):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, goal, status, created_at, updated_at
            FROM tasks
            WHERE id = %s AND user_id = %s
            """,
            (task_id, user_id),
        )
        task = cur.fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

        cur.execute(
            """
            SELECT id, action_type, payload_json, payload_hash, status, expires_at
            FROM approvals
            WHERE task_id = %s AND user_id = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (task_id, user_id),
        )
        approval_row = cur.fetchone()

        cur.execute(
            """
            SELECT event_type, metadata_json, created_at
            FROM audit_logs
            WHERE task_id = %s AND user_id = %s
            ORDER BY created_at ASC
            """,
            (task_id, user_id),
        )
        logs = [
            {
                "event_type": row[0],
                "metadata": row[1],
                "created_at": row[2].isoformat(),
            }
            for row in cur.fetchall()
        ]

    approval = None
    if approval_row and approval_row[4] == "pending":
        approval = {
            "approval_id": str(approval_row[0]),
            "action_type": approval_row[1],
            "payload_json": approval_row[2],
            "payload_hash": approval_row[3],
            "expires_at": approval_row[5].isoformat(),
        }

    return {
        "task_id": str(task[0]),
        "goal": task[1],
        "status": task[2],
        "created_at": task[3].isoformat(),
        "updated_at": task[4].isoformat(),
        "pending_approval": approval,
        "audit_logs": logs,
    }


@app.post("/v1/approvals/{approval_id}/approve")
def approve_action(
    approval_id: str,
    body: ApproveIn,
    user_id: str = Depends(get_current_user),
    conn=Depends(get_db),
):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT task_id, payload_json, payload_hash, status, expires_at
            FROM approvals
            WHERE id = %s AND user_id = %s
            """,
            (approval_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Approval not found")

        task_id, payload_json, stored_hash, status, expires_at = row

        if status != "pending":
            raise HTTPException(status_code=409, detail=f"Already {status}")
        if expires_at < datetime.now(timezone.utc):
            cur.execute("UPDATE approvals SET status = 'expired' WHERE id = %s", (approval_id,))
            raise HTTPException(status_code=410, detail="Approval expired")
        if body.payload_hash != stored_hash:
            raise HTTPException(status_code=400, detail="Payload hash mismatch")

        cur.execute(
            "UPDATE approvals SET status = 'approved', decided_at = NOW() WHERE id = %s",
            (approval_id,),
        )
        cur.execute("UPDATE tasks SET status = 'queued', updated_at = NOW() WHERE id = %s", (task_id,))
        cur.execute(
            """
            INSERT INTO audit_logs (user_id, task_id, event_type, metadata_json)
            VALUES (%s, %s, 'approval_granted', %s::jsonb)
            """,
            (user_id, task_id, json.dumps({"approval_id": approval_id})),
        )

    action_type = payload_json.get("action")
    idempotency_key = f"exec:{approval_id}"

    if not r.set(idempotency_key, "1", nx=True, ex=86400):
        return {"task_id": str(task_id), "status": "already_dispatched"}

    if action_type == "send_email":
        r.rpush(
            "agent:actions",
            json.dumps({
                "task_id": str(task_id),
                "approval_id": approval_id,
                "action_type": "send_email",
                "payload": payload_json,
                "payload_hash": stored_hash,
            }),
        )
    else:
        r.rpush(
            "agent:tasks",
            json.dumps({
                "task_id": str(task_id),
                "approval_id": approval_id,
                "url": payload_json["url"],
            }),
        )

    return {"task_id": str(task_id), "status": "queued", "idempotency_key": idempotency_key}


@app.post("/v1/approvals/{approval_id}/reject")
def reject_action(
    approval_id: str,
    user_id: str = Depends(get_current_user),
    conn=Depends(get_db),
):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT task_id, status FROM approvals WHERE id = %s AND user_id = %s",
            (approval_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Approval not found")

        task_id, status = row
        if status != "pending":
            raise HTTPException(status_code=409, detail=f"Already {status}")

        cur.execute(
            "UPDATE approvals SET status = 'rejected', decided_at = NOW() WHERE id = %s",
            (approval_id,),
        )
        cur.execute(
            "UPDATE tasks SET status = 'failed', updated_at = NOW() WHERE id = %s",
            (task_id,),
        )
        cur.execute(
            """
            INSERT INTO audit_logs (user_id, task_id, event_type, metadata_json)
            VALUES (%s, %s, 'approval_rejected', %s::jsonb)
            """,
            (user_id, task_id, json.dumps({"approval_id": approval_id})),
        )

    r.publish(
        f"task:{task_id}:events",
        json.dumps({"event": "failed", "data": {"error": "Rejected by user"}, "ts": int(time.time())}),
    )
    return {"task_id": str(task_id), "status": "rejected"}


@app.get("/v1/tasks/{task_id}/stream")
def stream_task(
    task_id: str,
    user_id: str = Depends(get_current_user),
    conn=Depends(get_db),
):
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM tasks WHERE id = %s AND user_id = %s", (task_id, user_id))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Task not found")

    def event_gen():
        pubsub = r.pubsub()
        pubsub.subscribe(f"task:{task_id}:events")
        try:
            for msg in pubsub.listen():
                if msg["type"] == "message":
                    yield f"data: {msg['data']}\n\n"
        finally:
            pubsub.close()

    return StreamingResponse(event_gen(), media_type="text/event-stream")
