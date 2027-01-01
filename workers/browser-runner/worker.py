import json
import os
import time
from pathlib import Path
from urllib.parse import urlparse

import redis
from playwright.sync_api import sync_playwright

REDIS_URL = os.environ["REDIS_URL"]
ARTIFACTS_DIR = Path(os.environ.get("ARTIFACTS_DIR", "/artifacts"))
ALLOWED_DOMAINS = {
    d.strip().lower()
    for d in os.environ.get("ALLOWED_DOMAINS", "").split(",")
    if d.strip()
}

QUEUE_NAME = "agent:tasks"
r = redis.Redis.from_url(REDIS_URL, decode_responses=True)


def is_allowed_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return any(host == d or host.endswith(f".{d}") for d in ALLOWED_DOMAINS)


def publish_event(task_id: str, event: str, data: dict) -> None:
    payload = json.dumps({"event": event, "data": data, "ts": int(time.time())})
    r.publish(f"task:{task_id}:events", payload)


def run_browser_job(job: dict) -> None:
    task_id = job["task_id"]
    url = job["url"]

    if not is_allowed_url(url):
        publish_event(task_id, "failed", {"error": f"Blocked domain: {url}"})
        return

    task_dir = ARTIFACTS_DIR / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    screenshot_path = task_dir / "step_1.png"

    publish_event(task_id, "step_started", {"step": 1, "action": "navigate", "url": url})

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = browser.new_context(viewport={"width": 1280, "height": 720})
        page = context.new_page()

        def route_handler(route):
            if is_allowed_url(route.request.url):
                route.continue_()
            else:
                route.abort()

        page.route("**/*", route_handler)
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
        title = page.title()
        page.screenshot(path=str(screenshot_path), full_page=False)
        browser.close()

    publish_event(
        task_id,
        "completed",
        {"title": title, "screenshot": str(screenshot_path)},
    )


def main() -> None:
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Worker started. Listening on '{QUEUE_NAME}'...")
    while True:
        item = r.blpop(QUEUE_NAME, timeout=5)
        if not item:
            continue
        _, raw_job = item
        try:
            job = json.loads(raw_job)
            run_browser_job(job)
        except Exception as exc:
            task_id = job.get("task_id", "unknown") if "job" in locals() else "unknown"
            publish_event(task_id, "failed", {"error": str(exc)})


if __name__ == "__main__":
    main()
