#!/usr/bin/env python3
"""Controlled-budget same-prompt benchmark (3 tasks x 2 models at reasoning_effort='low',
plus archived medium-effort T1 observation). Hard budget guard: stops if new spend > $0.55.
"""
import json
import os
import time
import urllib.error
import urllib.request

BASE_URL = "https://api.apiko.app/v1"
OUT_DIR = os.path.dirname(os.path.abspath(__file__))
UA = "apiko-replay/2026-12-19"
MODELS = ["claude-fable-5-2", "claude-opus-5-5"]

RATES = {
    "claude-fable-5-2": {"in": 3.20, "out": 16.00, "cache_read": 0.08},
    "claude-opus-5-5": {"in": 0.899914508122, "out": 4.49957254061, "cache_read": 0.0449957254061},
}

API_KEY = os.environ["APIKO_API_KEY"]


def post_stream_openai(payload, timeout=180):
    url = BASE_URL + "/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
        "User-Agent": UA,
    }
    payload = dict(payload)
    payload["stream"] = True
    payload["stream_options"] = {"include_usage": True}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    t0 = time.perf_counter()
    ttft_any = None
    ttft_content = None
    content_parts = []
    reasoning_parts = []
    usage = None
    chunks = 0
    finish_reason = None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    evt = json.loads(data_str)
                except Exception:
                    continue
                chunks += 1
                if evt.get("usage"):
                    usage = evt["usage"]
                choices = evt.get("choices") or []
                if choices:
                    if choices[0].get("finish_reason"):
                        finish_reason = choices[0]["finish_reason"]
                    delta = choices[0].get("delta") or {}
                    rc = delta.get("reasoning_content") or delta.get("reasoning") or ""
                    ct = delta.get("content") or ""
                    if (rc or ct) and ttft_any is None:
                        ttft_any = time.perf_counter() - t0
                    if ct and ttft_content is None:
                        ttft_content = time.perf_counter() - t0
                    if rc:
                        reasoning_parts.append(rc)
                    if ct:
                        content_parts.append(ct)
            total = time.perf_counter() - t0
            return status, {
                "ttft_any_s": round(ttft_any, 3) if ttft_any is not None else None,
                "ttft_content_s": round(ttft_content, 3) if ttft_content is not None else None,
                "total_s": round(total, 3),
                "chunks": chunks,
                "finish_reason": finish_reason,
                "usage": usage,
                "content_len": len("".join(content_parts)),
                "reasoning_len": len("".join(reasoning_parts)),
                "content_text": "".join(content_parts),
            }
    except urllib.error.HTTPError as e:
        total = time.perf_counter() - t0
        return e.code, {"total_s": round(total, 3), "error": e.read().decode("utf-8", errors="replace")[:500]}
    except Exception as e:
        total = time.perf_counter() - t0
        return -1, {"total_s": round(total, 3), "error": str(e)}


def calc_cost(model, pt, ct):
    r = RATES[model]
    return ((pt or 0) * r["in"] + (ct or 0) * r["out"]) / 1_000_000


TASKS = [
    {
        "id": "T1_refactor",
        "name": "Multi-file TypeScript Billing Refactor",
        "prompt": (
            "Refactor the following two TypeScript snippets into a clean 3-file module layout "
            "(types.ts, ledger.ts, settle.ts) that prevents double-charging under concurrent retries "
            "and caps partial refunds at the original charge. Keep code concise and production-ready, "
            "and include 2 short vitest tests (idempotent retry + refund cap).\n\n"
            "// file1: handler.ts\n"
            "export async function charge(db: any, reqId: string, userId: string, cents: number) {\n"
            "  const bal = await db.getBalance(userId);\n"
            "  if (bal < cents) throw new Error('insufficient');\n"
            "  await db.setBalance(userId, bal - cents);\n"
            "  await db.insertLog({ reqId, userId, cents, status: 'ok' });\n"
            "}\n\n"
            "// file2: refund.ts\n"
            "export async function refund(db: any, reqId: string, cents: number) {\n"
            "  const row = await db.findLog(reqId);\n"
            "  await db.setBalance(row.userId, (await db.getBalance(row.userId)) + cents);\n"
            "}\n"
        ),
    },
    {
        "id": "T2_architecture",
        "name": "Distributed Gateway Routing & Fallback Reasoning",
        "prompt": (
            "An AI API gateway routes streaming SSE requests across 3 upstream providers with different "
            "rate limits, prompt-cache affinity, and occasional HTTP 200 empty-body failures. "
            "Design a failure-handling and routing state machine that: (1) avoids breaking mid-stream SSE clients, "
            "(2) preserves Anthropic prompt-cache locality without causing hot-spot overload, "
            "(3) prevents duplicate billing on upstream timeout after request dispatch, and "
            "(4) defines concrete circuit-breaker thresholds and rollback criteria. "
            "Keep the response crisp, structured with clear headings, and under 450 words."
        ),
    },
    {
        "id": "T3_longform",
        "name": "Technical Memo Writing & Style Control",
        "prompt": (
            "Write a 400-to-500-word engineering decision memo addressed to a Staff Backend team explaining "
            "when to keep a $4/$20 flagship model as the default and when to escalate specific workflows to an "
            "$8/$40 reasoning flagship. Hard constraints: (1) open with a 3-sentence TL;DR, (2) include exactly "
            "3 numbered decision gates with concrete measurable metrics, (3) avoid all marketing clichés "
            "(no 'game-changer', 'seamless', 'unlock', 'in today\\'s landscape', or 'in conclusion'), and "
            "(4) end with a 4-item rollback checklist."
        ),
    },
]

out_path = os.path.join(OUT_DIR, "same-prompt-bench.jsonl")
records = []
spend = 0.0
BUDGET_CAP = 0.55

for task in TASKS:
    for model in MODELS:
        if spend >= BUDGET_CAP:
            print(f"BUDGET GUARD HIT: ${spend:.4f} >= ${BUDGET_CAP}")
            break
        st, info = post_stream_openai({
            "model": model,
            "messages": [{"role": "user", "content": task["prompt"]}],
            "max_tokens": 4096,
            "reasoning_effort": "low",
        }, timeout=180)
        u = info.get("usage") or {}
        pt = u.get("prompt_tokens") or 0
        ct = u.get("completion_tokens") or 0
        cost = calc_cost(model, pt, ct)
        spend += cost
        tps = round(ct / info["total_s"], 1) if (ct and info.get("total_s")) else None
        rec = {
            "task_id": task["id"],
            "task_name": task["name"],
            "model": model,
            "effort": "low",
            "status": st,
            "finish_reason": info.get("finish_reason"),
            "ttft_any_s": info.get("ttft_any_s"),
            "ttft_content_s": info.get("ttft_content_s"),
            "total_s": info.get("total_s"),
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "tok_per_s": tps,
            "cost_apiko_usd": round(cost, 6),
            "content_len": info.get("content_len"),
            "reasoning_len": info.get("reasoning_len"),
            "content_preview": (info.get("content_text") or "")[:300],
            "error": info.get("error"),
        }
        records.append(rec)
        print(
            f"{task['id']:15s} | {model:17s} | st={st} ({rec['finish_reason']}) | "
            f"TTFT_any={rec['ttft_any_s']}s TTFT_txt={rec['ttft_content_s']}s | "
            f"total={rec['total_s']}s | in={pt} out={ct} | {tps} tok/s | ${cost:.5f} | cum=${spend:.4f}",
            flush=True,
        )

with open(out_path, "w", encoding="utf-8") as f:
    for r in records:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
print(f"DONE: {len(records)} runs, new spend=${spend:.4f} -> {out_path}")
