#!/usr/bin/env python3
"""Deep evaluation suite for Claude Fable 5.2 vs Claude Opus 5.5 on APIKO:
Part A: max_tokens=1024 x dual-protocol (OpenAI /v1/chat/completions vs Anthropic /v1/messages)
        to isolate why Fable 5.2 reported >4096 completion_tokens on OpenAI endpoint.
Part B: n=3 auto-graded Python coding task (idempotent token-bucket / interval merger)
        at matched effort='low', max_tokens=8192 to measure Pass@3 and Cost per Accepted Task.
Hard budget cap: $0.60.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

BASE_URL = "https://api.apiko.app/v1"
OUT_DIR = os.path.dirname(os.path.abspath(__file__))
UA = "apiko-deep-eval/2026-12-19"
MODELS = ["claude-fable-5-2", "claude-opus-5-5"]

RATES = {
    "claude-fable-5-2": {"in": 3.20, "out": 16.00},
    "claude-opus-5-5": {"in": 0.899914508122, "out": 4.49957254061},
}

API_KEY = os.environ["APIKO_API_KEY"]


def post_json(path, payload, timeout=180):
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    if path.startswith("/messages"):
        headers["x-api-key"] = API_KEY
        headers["anthropic-version"] = "2023-06-01"
    else:
        headers["Authorization"] = f"Bearer {API_KEY}"
    req = urllib.request.Request(BASE_URL + path, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8", errors="replace"))
            return r.status, round(time.perf_counter() - t0, 3), body
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"_raw": raw[:500]}
        return e.code, round(time.perf_counter() - t0, 3), body
    except Exception as e:
        return -1, round(time.perf_counter() - t0, 3), {"error": str(e)}


def calc_cost(model, pt, ct):
    r = RATES[model]
    return ((pt or 0) * r["in"] + (ct or 0) * r["out"]) / 1_000_000


spend = 0.0
BUDGET_CAP = 0.60

# === PART A: max_tokens=1024 dual-protocol probe ===
probe_prompt = (
    "Write a detailed, numbered 15-point checklist for migrating an AI gateway from "
    "Claude Opus 5.5 to Claude Fable 5.2, explaining each point in 2-3 sentences."
)
probe_rows = []
print("=== PART A: max_tokens=1024 dual-protocol probe ===", flush=True)
for model in MODELS:
    # OpenAI /v1/chat/completions
    st, el, body = post_json("/chat/completions", {
        "model": model,
        "messages": [{"role": "user", "content": probe_prompt}],
        "reasoning_effort": "low",
        "max_tokens": 1024,
    })
    u = body.get("usage") or {}
    pt, ct = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
    ch = (body.get("choices") or [{}])[0]
    fr = ch.get("finish_reason")
    content = (ch.get("message") or {}).get("content") or ""
    cost = calc_cost(model, pt, ct)
    spend += cost
    row = {
        "model": model, "endpoint": "openai", "max_tokens_req": 1024, "effort": "low",
        "status": st, "elapsed_s": el, "finish_reason": fr,
        "prompt_tokens": pt, "completion_tokens": ct, "content_chars": len(content),
        "cost_usd": round(cost, 6), "err": body.get("error"),
    }
    probe_rows.append(row)
    print(f"  {model:17s} | openai    | st={st} fr={fr} | in={pt} out={ct} chars={len(content)} | ${cost:.5f}", flush=True)

    # Anthropic /v1/messages
    st, el, body = post_json("/messages", {
        "model": model,
        "max_tokens": 1024,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "low"},
        "messages": [{"role": "user", "content": probe_prompt}],
    })
    u = body.get("usage") or {}
    pt, ct = u.get("input_tokens", 0), u.get("output_tokens", 0)
    th = (u.get("output_tokens_details") or {}).get("thinking_tokens")
    sr = body.get("stop_reason")
    blocks = body.get("content") or []
    text_chars = sum(len(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    cost = calc_cost(model, pt, ct)
    spend += cost
    row = {
        "model": model, "endpoint": "anthropic", "max_tokens_req": 1024, "effort": "low",
        "status": st, "elapsed_s": el, "stop_reason": sr,
        "input_tokens": pt, "output_tokens": ct, "thinking_tokens": th, "text_chars": text_chars,
        "cost_usd": round(cost, 6), "err": body.get("error"),
    }
    probe_rows.append(row)
    print(f"  {model:17s} | anthropic | st={st} sr={sr} | in={pt} out={ct} think={th} chars={text_chars} | ${cost:.5f}", flush=True)

with open(os.path.join(OUT_DIR, "max-tokens-probe.jsonl"), "w", encoding="utf-8") as f:
    for r in probe_rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

# === PART B: n=3 auto-graded coding task (Cost per Accepted Task) ===
coding_prompt = (
    "Implement a Python class `IdempotentLedger` in a single ```python code block with NO external dependencies.\n"
    "Requirements:\n"
    "1. `__init__(self, initial_balances: dict[str, int])`: balances in integer cents.\n"
    "2. `charge(self, req_id: str, user_id: str, cents: int) -> dict`: "
    "   - Reject non-positive `cents` with `ValueError`.\n"
    "   - If `req_id` was already processed with the SAME `(user_id, cents)`, return the exact original receipt without charging again (`duplicate: True`).\n"
    "   - If `req_id` was already processed with a DIFFERENT `(user_id, cents)`, raise `ValueError('idempotency conflict')`.\n"
    "   - If balance < cents, raise `ValueError('insufficient funds')` without recording `req_id`.\n"
    "   - Otherwise deduct balance and return `{'req_id': req_id, 'user_id': user_id, 'charged': cents, 'balance': new_bal, 'duplicate': False}`.\n"
    "3. `refund(self, req_id: str, refund_id: str, cents: int) -> dict`: "
    "   - Reject non-positive `cents` or unknown `req_id` with `ValueError`.\n"
    "   - Idempotent on `refund_id`: same `(req_id, cents)` returns original receipt with `duplicate: True`; conflicting params raise `ValueError`.\n"
    "   - Total cumulative refunds for `req_id` must never exceed the original charged amount (raise `ValueError('refund exceeds charge')`).\n"
    "   - Otherwise credit user balance and return `{'refund_id': refund_id, 'req_id': req_id, 'refunded': cents, 'balance': new_bal, 'duplicate': False}`.\n"
    "4. `balance(self, user_id: str) -> int`: return current integer balance (default 0).\n"
    "Output ONLY the Python code block."
)

HIDDEN_TESTS = """
led = IdempotentLedger({"u1": 1000})
# 1. Normal charge
r1 = led.charge("c1", "u1", 400)
assert r1["charged"] == 400 and r1["balance"] == 600 and r1["duplicate"] is False
# 2. Idempotent retry
r1_dup = led.charge("c1", "u1", 400)
assert r1_dup["duplicate"] is True and led.balance("u1") == 600
# 3. Conflicting req_id
try:
    led.charge("c1", "u1", 300)
    raise AssertionError("expected ValueError on conflict")
except ValueError:
    pass
# 4. Insufficient funds must not burn req_id
try:
    led.charge("c2", "u1", 700)
    raise AssertionError("expected ValueError on insufficient")
except ValueError:
    pass
assert led.balance("u1") == 600
r2 = led.charge("c2", "u1", 500)
assert r2["balance"] == 100 and r2["duplicate"] is False
# 5. Partial refunds + idempotent refund + cap
rf1 = led.refund("c1", "rf1", 250)
assert rf1["balance"] == 350 and rf1["duplicate"] is False
rf1_dup = led.refund("c1", "rf1", 250)
assert rf1_dup["duplicate"] is True and led.balance("u1") == 350
try:
    led.refund("c1", "rf2", 200)  # 250 + 200 > 400
    raise AssertionError("expected ValueError on refund cap")
except ValueError:
    pass
rf3 = led.refund("c1", "rf3", 150)  # 250 + 150 == 400 exact cap
assert rf3["balance"] == 500 and led.balance("u1") == 500
# 6. Unknown req_id & non-positive
for fn in [
    lambda: led.charge("c3", "u1", 0),
    lambda: led.refund("unknown", "rf4", 10),
    lambda: led.refund("c1", "rf5", -5),
]:
    try:
        fn()
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
"""

def grade_code(content):
    m = re.search(r"```(?:python)?\s*\n(.*?)```", content, re.S)
    code = m.group(1) if m else content
    ns = {}
    try:
        exec(code, ns, ns)
        exec(HIDDEN_TESTS, ns, ns)
        return True, "PASS (6/6 hidden assertions)"
    except Exception as e:
        return False, f"FAIL: {type(e).__name__}: {e}"

print("\n=== PART B: n=3 auto-graded coding task (effort=low, max_tokens=8192) ===", flush=True)
eval_rows = []
for run_idx in (1, 2, 3):
    for model in MODELS:
        if spend >= BUDGET_CAP:
            print(f"BUDGET GUARD HIT: ${spend:.4f} >= ${BUDGET_CAP}", flush=True)
            break
        st, el, body = post_json("/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": coding_prompt}],
            "reasoning_effort": "low",
            "max_tokens": 8192,
        })
        u = body.get("usage") or {}
        pt, ct = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
        ch = (body.get("choices") or [{}])[0]
        fr = ch.get("finish_reason")
        content = (ch.get("message") or {}).get("content") or ""
        passed, msg = grade_code(content) if st == 200 else (False, f"HTTP {st}")
        cost = calc_cost(model, pt, ct)
        spend += cost
        row = {
            "task": "IdempotentLedger_6asserts", "run": run_idx, "model": model,
            "effort": "low", "max_tokens_req": 8192, "status": st, "finish_reason": fr,
            "elapsed_s": el, "prompt_tokens": pt, "completion_tokens": ct,
            "passed": passed, "grade_msg": msg, "cost_usd": round(cost, 6),
        }
        eval_rows.append(row)
        print(f"  r{run_idx} | {model:17s} | st={st} fr={fr} | pass={str(passed):5s} | {el:5.1f}s | in={pt} out={ct} | ${cost:.5f} | {msg}", flush=True)

with open(os.path.join(OUT_DIR, "auto-graded-eval.jsonl"), "w", encoding="utf-8") as f:
    for r in eval_rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

print(f"\nTOTAL DEEP EVAL SPEND: ${spend:.4f}", flush=True)
for model in MODELS:
    ms = [r for r in eval_rows if r["model"] == model]
    passed_n = sum(1 for r in ms if r["passed"])
    tot_cost = sum(r["cost_usd"] for r in ms)
    avg_out = sum(r["completion_tokens"] for r in ms) / len(ms) if ms else 0
    cpat = tot_cost / passed_n if passed_n else None
    print(f"  SUMMARY {model:17s}: {passed_n}/{len(ms)} passed | avg_out={avg_out:.0f} | total=${tot_cost:.5f} | cost/accepted=${cpat:.5f}" if cpat else f"  SUMMARY {model}: 0 passed")
