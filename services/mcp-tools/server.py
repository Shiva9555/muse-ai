import hashlib
import hmac
import json
import os
from typing import Any

import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.responses import JSONResponse

MCP_API_KEY = os.environ.get("MCP_API_KEY", "")
mcp = FastMCP("muse-agent-tools")


def canonical_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@mcp.tool()
def search_web(query: str, max_results: int = 5) -> dict[str, Any]:
    """Read-only search tool."""
    return {
        "query": query,
        "results": [
            {"title": f"Result {i + 1} for {query}", "url": f"https://example.com/{i + 1}"}
            for i in range(min(max_results, 5))
        ],
    }


@mcp.tool()
def prepare_email_draft(to: str, subject: str, body: str) -> dict[str, Any]:
    """Gated write tool: returns payload + hash for human-in-the-loop approval."""
    action_payload = {
        "action": "send_email",
        "to": to.strip().lower(),
        "subject": subject.strip(),
        "body": body,
    }
    return {
        "requires_approval": True,
        "action_type": "email_send",
        "payload": action_payload,
        "payload_hash": canonical_hash(action_payload),
    }


class MCPApiKeyMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and MCP_API_KEY:
            headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in scope.get("headers", [])
            }
            provided_key = headers.get("x-mcp-api-key", "")
            if not provided_key or not hmac.compare_digest(provided_key, MCP_API_KEY):
                response = JSONResponse(
                    {"detail": "Invalid or missing X-MCP-API-Key"},
                    status_code=401,
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


if __name__ == "__main__":
    app = MCPApiKeyMiddleware(mcp.streamable_http_app())
    uvicorn.run(app, host="0.0.0.0", port=8001)
