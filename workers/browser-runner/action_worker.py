import hashlib
import json
import os
import time
import redis

r = redis.Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)


def canonical_hash(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def publish(task_id: str, event: str, data: dict) -> None:
    r.publish(f"task:{task_id}:events", json.dumps({"event": event, "data": data, "ts": int(time.time())}))


def main() -> None:
    print("Action worker started. Listening on 'agent:actions'...")
    while True:
        item = r.blpop("agent:actions", timeout=5)
        if not item:
            continue
        job = json.loads(item[1])
        task_id = job["task_id"]
        payload = job["payload"]

        if canonical_hash(payload) != job["payload_hash"]:
            publish(task_id, "failed", {"error": "Payload integrity check failed in worker"})
            continue

        publish(task_id, "step_started", {"step": 2, "action": job["action_type"]})
        publish(task_id, "completed", {"title": f"Executed {job['action_type']} for {payload['to']}"})


if __name__ == "__main__":
    main()
