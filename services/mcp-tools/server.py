import hashlib
import json
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("muse-agent-tools")


def canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@mcp.tool()
def search_web_docs(query: str, max_results: int = 5) -> dict[str, Any]:
    """Read-only tool: safe to execute without human approval."""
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


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8001)
