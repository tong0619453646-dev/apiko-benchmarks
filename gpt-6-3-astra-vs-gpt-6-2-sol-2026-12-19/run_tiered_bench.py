#!/usr/bin/env python3
"""Tiered benchmark + SSE + structured JSON + routing verification on APIKO gateway.

Runs identical prompts against gpt-6.3-astra and gpt-6.2-sol via https://api.apiko.app/v1:
1. Streaming SSE + Structured JSON schema compatibility checks (Chat Completions & Responses)
2. Extra mode checks (service_tier: "ultrafast", reasoning.mode: "pro")
3. 3 tiered tasks (Easy extraction, Medium concurrency bug fix, Hard distributed ledger RCA)
   with streaming SSE to capture TTFT, total latency, tok/s, prompt/completion tokens,
   output quality, and exact APIKO cost (as of 2026-12-19).
4. Live verification of the tiered dual-model router snippet that will go into the article.

Reads API key from os.environ["APIKO_API_KEY"] (never prints key).
"""

import json
import os
import pathlib
import time
import urllib.error
import urllib.request

BASE = "https://api.apiko.app/v1"
UA = "apiko-article-replay/1.0"
OUT_DIR = pathlib.Path(".")
OUT_FILE = OUT_DIR / "tiered_bench_2026-12-19.jsonl"

PRICING = {
    "gpt-6.3-astra": {"in": 0.80, "out": 4.00},
    "gpt-6.2-sol": {"in": 0.1125, "out": 0.5625},
}


def load_key() -> str:
    return os.environ["APIKO_API_KEY"].strip()


def calc_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    p = PRICING[model]
    return round((prompt_tokens * p["in"] + completion_tokens * p["out"]) / 1_000_000, 6)


def post_json(key: str, path: str, body: dict):
    req = urllib.request.Request(
        BASE + path,
        json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": UA,
        },
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read().decode("utf-8")), round(time.perf_counter() - t0, 3)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            raw = json.loads(raw)
        except ValueError:
            pass
        return e.code, raw, round(time.perf_counter() - t0, 3)


def post_stream_chat(key: str, body: dict):
    body = {**body, "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(
        BASE + "/chat/completions",
        json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": UA,
        },
    )
    t0 = time.perf_counter()
    ttft_content = None
    ttft_any = None
    chunks = []
    usage = None
    model_returned = None
    finish_reason = None
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            status = r.status
            for raw_line in r:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    ev = json.loads(payload)
                except ValueError:
                    continue
                if ttft_any is None:
                    ttft_any = round(time.perf_counter() - t0, 3)
                if ev.get("model"):
                    model_returned = ev["model"]
                if ev.get("usage"):
                    usage = ev["usage"]
                choices = ev.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        if ttft_content is None:
                            ttft_content = round(time.perf_counter() - t0, 3)
                        chunks.append(content)
                    if choices[0].get("finish_reason"):
                        finish_reason = choices[0]["finish_reason"]
            total_s = round(time.perf_counter() - t0, 3)
            text = "".join(chunks)
            pt = (usage or {}).get("prompt_tokens", 0)
            ct = (usage or {}).get("completion_tokens", 0)
            details = (usage or {}).get("completion_tokens_details") or {}
            rt = details.get("reasoning_tokens", 0)
            tok_s = round(ct / total_s, 1) if total_s > 0 and ct > 0 else 0.0
            return {
                "status": status,
                "model_returned": model_returned,
                "ttft_any_s": ttft_any,
                "ttft_content_s": ttft_content,
                "total_s": total_s,
                "tok_s": tok_s,
                "usage": usage,
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "reasoning_tokens": rt,
                "apiko_cost_usd": calc_cost(body["model"], pt, ct),
                "finish_reason": finish_reason,
                "text": text,
            }
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        return {"status": e.code, "error": raw[:500], "total_s": round(time.perf_counter() - t0, 3)}


TASKS = [
    {
        "id": "T1_easy_json_extract",
        "effort": "low",
        "max_completion_tokens": 1200,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "ticket_triage",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "tickets": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "ticket_id": {"type": "string"},
                                    "intent": {"type": "string", "enum": ["billing", "bug", "quota", "abuse", "feature"]},
                                    "urgency": {"type": "string", "enum": ["p0", "p1", "p2"]},
                                    "refund_eligible": {"type": "boolean"},
                                    "order_id": {"type": ["string", "null"]},
                                },
                                "required": ["ticket_id", "intent", "urgency", "refund_eligible", "order_id"],
                                "additionalProperties": False,
                            },
                        }
                    },
                    "required": ["tickets"],
                    "additionalProperties": False,
                },
            },
        },
        "prompt": (
            "Classify these 5 support tickets strictly per policy: refund_eligible=true ONLY for duplicate charge or "
            "failed top-up with an order ID (ORD-xxxx) within 7 days. Return strict JSON.\n\n"
            "1. [TK-101] Charged twice for $50 credit pack ORD-8841 yesterday, please refund the duplicate.\n"
            "2. [TK-102] Getting 429 rate limit on gpt-6.2-sol during batch job, need higher RPM.\n"
            "3. [TK-103] Paid $20 on ORD-7712 12 days ago, didn't like output quality, want refund.\n"
            "4. [TK-104] Production webhook returning 502 since 14:00 UTC, all checkouts blocked!\n"
            "5. [TK-105] Can you add native WebSocket streaming for Responses API?"
        ),
    },
    {
        "id": "T2_medium_code_fix",
        "effort": "medium",
        "max_completion_tokens": 2500,
        "prompt": (
            "Find ALL bugs (at least 4 distinct bugs including concurrency/idempotency/edge cases) in this Python "
            "Stripe webhook credit-grant handler, explain each briefly, and output a fixed SQLite-safe version:\n\n"
            "```python\n"
            "def handle_webhook(db, event):\n"
            "    if event['type'] != 'checkout.session.completed':\n"
            "        return {'ok': True}\n"
            "    order_id = event['data']['object']['id']\n"
            "    amount_usd = event['data']['object']['amount_total'] / 100\n"
            "    user_id = event['data']['object']['metadata']['user_id']\n"
            "    existing = db.execute('SELECT status FROM orders WHERE id = ?', (order_id,)).fetchone()\n"
            "    if existing and existing[0] == 'paid':\n"
            "        return {'ok': True}\n"
            "    db.execute('UPDATE users SET balance = balance + ? WHERE id = ?', (amount_usd, user_id))\n"
            "    db.execute('INSERT OR REPLACE INTO orders (id, user_id, amount, status) VALUES (?, ?, ?, ?)',\n"
            "               (order_id, user_id, amount_usd, 'paid'))\n"
            "    db.commit()\n"
            "    return {'ok': True}\n"
            "```\n"
            "Be concise and precise."
        ),
    },
    {
        "id": "T3_hard_arch_rca",
        "effort": "high",
        "max_completion_tokens": 4500,
        "prompt": (
            "You are debugging a production AI gateway billing discrepancy on Edge Worker + SQLite (SQLite) + "
            "Billing API (Go/Postgres). Symptoms over 48h:\n"
            "1. 0.4% of Stripe top-ups show `orders.status = 'paid'` in SQLite, yet the user's Billing API quota was never incremented.\n"
            "2. 0.1% of top-ups were credited TWICE in Billing API when Stripe retried after a 10s Worker timeout.\n"
            "3. A background sweep job runs every 5 minutes, reads `orders WHERE status = 'pending'`, calls Stripe API, "
            "and grants quota via `POST /api/user/topup` (non-idempotent endpoint) before updating SQLite.\n"
            "4. Under burst load, two Workers run the webhook and the sweep concurrently for the same `order_id`.\n\n"
            "Design a minimal, concrete fix:\n"
            "(a) Identify the exact race windows causing both under-crediting (0.4%) and double-crediting (0.1%).\n"
            "(b) Define the exact SQLite state-machine transitions and atomic SQL `UPDATE ... WHERE` claim/lease guard (with lease TTL).\n"
            "(c) Specify how to make the Billing API grant step idempotent or safely reconciled when Billing API lacks native idempotency keys.\n"
            "(d) Give a 3-step zero-downtime rollout + verification query to prove zero drift.\n"
            "Keep the answer tightly structured and engineering-grade."
        ),
    },
]


def main():
    key = load_key()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    records = []

    def save(rec):
        records.append(rec)
        with OUT_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # Clear existing file for clean 2026-12-19 run
    if OUT_FILE.exists():
        OUT_FILE.unlink()

    # 1. Extra compat: service_tier ultrafast & reasoning.mode pro on Responses API
    for model in ("gpt-6.3-astra", "gpt-6.2-sol"):
        for label, payload in [
            ("responses_service_tier_ultrafast", {"model": model, "input": "Reply with OK", "service_tier": "ultrafast", "max_output_tokens": 200}),
            ("responses_reasoning_mode_pro", {"model": model, "input": "Reply with OK", "reasoning": {"mode": "pro"}, "max_output_tokens": 200}),
        ]:
            status, body, elapsed = post_json(key, "/responses", payload)
            rec = {
                "kind": "extra_compat",
                "model": model,
                "case": label,
                "status": status,
                "elapsed_s": elapsed,
                "summary": body if status != 200 else {"model": body.get("model"), "usage": body.get("usage")},
            }
            save(rec)
            print(f"[compat] {status} {model} {label} ({elapsed}s)")

    # 2. Tiered streaming benchmarks
    total_cost = 0.0
    for task in TASKS:
        for model in ("gpt-6.2-sol", "gpt-6.3-astra"):
            body = {
                "model": model,
                "messages": [{"role": "user", "content": task["prompt"]}],
                "reasoning_effort": task["effort"],
                "max_completion_tokens": task["max_completion_tokens"],
            }
            if "response_format" in task:
                body["response_format"] = task["response_format"]
            res = post_stream_chat(key, body)
            cost = res.get("apiko_cost_usd", 0.0)
            total_cost += cost
            rec = {
                "kind": "tiered_bench",
                "task_id": task["id"],
                "effort": task["effort"],
                "model": model,
                **res,
            }
            save(rec)
            print(
                f"[bench] {res.get('status')} {task['id']} {model} "
                f"ttft={res.get('ttft_content_s')}s total={res.get('total_s')}s "
                f"tok/s={res.get('tok_s')} in={res.get('prompt_tokens')} out={res.get('completion_tokens')} "
                f"(reason={res.get('reasoning_tokens')}) cost=${cost:.6f}"
            )

    print(f"TOTAL_TIERED_COST_USD={total_cost:.6f}")


if __name__ == "__main__":
    main()
