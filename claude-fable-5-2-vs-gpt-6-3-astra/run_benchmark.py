#!/usr/bin/env python3
"""
6-Task × 3-Run (36 calls) Automated-Grading Benchmark on APIKO (/v1/chat/completions)
Models: claude-fable-5-2 vs gpt-6.3-astra
Runs per model per task: 2 × low + 1 × medium (max_tokens=4096, stream=True)
Objective automated grading for every task (Python/asyncio execution, SQLite execution, exact numeric/JSON assertions, RFC structural rubric).
Hard budget guard: stops scheduling new calls if cumulative APIKO cost exceeds $0.90.
Date: 2026-12-18
"""
import asyncio
import concurrent.futures
import json
import re
import sqlite3
import statistics
import threading
import time
import urllib.request
from pathlib import Path

BASE_URL = "https://api.apiko.app"
OUT_DIR = Path(".")
OUT_DIR.mkdir(parents=True, exist_ok=True)
import os
API_KEY = os.environ["APIKO_API_KEY"]
UA = "apiko-eval-suite/2.0"

PRICING = {
    "claude-fable-5-2": {"in": 3.20, "out": 16.00},
    "gpt-6.3-astra": {"in": 0.80, "out": 4.00},
}
OFFICIAL = {"in": 8.00, "out": 40.00}

BUDGET_CAP_USD = 0.90
cost_lock = threading.Lock()
spent_usd = 0.0


def extract_code(text: str, lang: str = "python") -> str:
    m = re.search(rf"```{lang}\s*\n([\s\S]*?)```", text, re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"```\s*\n([\s\S]*?)```", text)
    return m.group(1).strip() if m else text.strip()


def extract_json(text: str) -> dict:
    raw = extract_code(text, "json")
    try:
        return json.loads(raw)
    except Exception:
        m = re.search(r"\{[\s\S]*\}", text)
        if m:
            return json.loads(m.group(0))
        raise


# --- Automated Graders ---

def grade_t1_async_limiter(text: str) -> tuple[bool, str]:
    code = extract_code(text, "python")
    ns = {}
    try:
        exec(code, ns)
        RL = ns.get("RateLimiter")
        if RL is None:
            return False, "missing RateLimiter class"
        if "monotonic" not in code:
            return False, "does not use time.monotonic"

        async def _test():
            rl = RL(rate_per_sec=20.0, capacity=2)
            # 1. Invalid cost > capacity should raise ValueError
            try:
                await rl.acquire(cost=3, timeout=0.2)
                return False, "cost > capacity did not raise ValueError"
            except ValueError:
                pass
            # 2. Immediate burst of 2 succeeds
            assert await rl.acquire(cost=1, timeout=0.5) is True
            assert await rl.acquire(cost=1, timeout=0.5) is True
            # 3. Timeout returns False when exhausted and timeout is tiny
            ok_short = await rl.acquire(cost=2, timeout=0.01)
            if ok_short is not False:
                return False, f"expected False on tiny timeout, got {ok_short}"
            # 4. Cancellation does not break subsequent acquire
            t = asyncio.create_task(rl.acquire(cost=2, timeout=1.0))
            await asyncio.sleep(0.005)
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
            await asyncio.sleep(0.12)
            assert await rl.acquire(cost=1, timeout=0.5) is True
            return True, "all 4 asyncio assertions passed"

        return asyncio.run(_test())
    except Exception as e:
        return False, f"exec/test error: {e}"


def grade_t2_sql_ledger(text: str) -> tuple[bool, str]:
    code = extract_code(text, "python")
    ns = {}
    try:
        exec(code, ns)
        fn = ns.get("debit_idempotent")
        if fn is None:
            return False, "missing debit_idempotent function"
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE wallets (user_id TEXT PRIMARY KEY, balance_cents INTEGER NOT NULL CHECK(balance_cents >= 0))")
        conn.execute("CREATE TABLE ledger (tx_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, amount_cents INTEGER NOT NULL)")
        conn.execute("INSERT INTO wallets VALUES ('u1', 1000)")
        conn.commit()
        # 1. Normal debit
        r1 = fn(conn, "tx1", "u1", 300)
        bal1 = conn.execute("SELECT balance_cents FROM wallets WHERE user_id='u1'").fetchone()[0]
        if bal1 != 700:
            return False, f"expected balance 700 after first debit, got {bal1}"
        # 2. Idempotent replay with same tx_id must NOT debit again
        r2 = fn(conn, "tx1", "u1", 300)
        bal2 = conn.execute("SELECT balance_cents FROM wallets WHERE user_id='u1'").fetchone()[0]
        if bal2 != 700:
            return False, f"duplicate tx_id debited twice: balance={bal2}"
        # 3. Insufficient balance must raise ValueError and keep balance 700
        try:
            fn(conn, "tx2", "u1", 800)
            return False, "insufficient funds did not raise ValueError"
        except ValueError:
            pass
        bal3 = conn.execute("SELECT balance_cents FROM wallets WHERE user_id='u1'").fetchone()[0]
        if bal3 != 700:
            return False, f"balance mutated on failed debit: {bal3}"
        # 4. Non-positive amount must raise ValueError
        try:
            fn(conn, "tx3", "u1", 0)
            return False, "zero amount did not raise ValueError"
        except ValueError:
            pass
        return True, "all 4 sqlite idempotency assertions passed"
    except Exception as e:
        return False, f"exec/test error: {e}"


def grade_t3_272k_math(text: str) -> tuple[bool, str]:
    try:
        j = extract_json(text)
        # Expected values for 272,000 vs 272,001 uncached input + 4,000 output:
        # 272,000: Fable/Astra official = 0.272*8 + 0.004*40 = 2.176 + 0.16 = 2.336
        # 272,001: Astra official = 0.272001*16 + 0.004*60 = 4.352016 + 0.24 = 4.592016
        # 272,000: Astra APIKO = 0.272*0.8 + 0.004*4 = 0.2176 + 0.016 = 0.2336
        # 272,001: Astra APIKO = 0.272001*1.6 + 0.004*6 = 0.4352016 + 0.024 = 0.4592016
        # 272,001: Fable APIKO = 0.272001*3.2 + 0.004*16 = 0.8704032 + 0.064 = 0.9344032
        # pct_jump = (4.592016 - 2.336) / 2.336 * 100 = 96.576%
        checks = {
            "astra_official_272000": (2.336, 0.002),
            "astra_official_272001": (4.592, 0.002),
            "astra_apiko_272000": (0.2336, 0.001),
            "astra_apiko_272001": (0.4592, 0.001),
            "fable_apiko_272001": (0.9344, 0.001),
            "pct_jump": (96.6, 0.2),
        }
        for k, (exp, tol) in checks.items():
            if k not in j:
                return False, f"missing key {k}"
            val = float(j[k])
            if abs(val - exp) > tol:
                return False, f"{k}={val} != expected {exp} (±{tol})"
        return True, "all 6 exact boundary values verified"
    except Exception as e:
        return False, f"json/math error: {e}"


def build_incident_log():
    lines = []
    services = ["edge-nginx", "apiko-router", "billing-worker", "upstream-proxy", "cache-node-02"]
    for i in range(1, 65):
        mm = 10 + (i // 6)
        ss = (i * 7) % 60
        svc = services[i % len(services)]
        req_id = f"req_9a{i:04d}"
        if i == 18:
            lines.append(f"2026-12-18T02:{mm:02d}:{ss:02d}Z WARN upstream-proxy req={req_id} status=429 retry_after=12s active_conns=412")
        elif i == 31:
            lines.append(f"2026-12-18T02:{mm:02d}:{ss:02d}Z WARN billing-worker req=req_9a0031 prompt_tokens=275120 tier=short_context_272k note='applied <=272K rate'")
        elif i == 44:
            lines.append(f"2026-12-18T02:09:03Z ERROR cache-node-02 req={req_id} keys_evicted=14820 hit_rate=0.09 (clock_skew_4m_behind)")
        elif i == 56:
            lines.append(f"2026-12-18T02:{mm:02d}:{ss:02d}Z ERROR upstream-proxy req=req_9a0056 status=504 timeout_ms=100210")
            lines.append(f"2026-12-18T02:{mm:02d}:{(ss+1)%60:02d}Z INFO edge-nginx req=req_9a0056 status=200 upstream_status=504")
        else:
            lines.append(f"2026-12-18T02:{mm:02d}:{ss:02d}Z INFO {svc} req={req_id} status=200 latency_ms={180+(i%5)*30} prompt_tokens={1200+i*15}")
    return "\n".join(lines)


def grade_t4_log_json(text: str) -> tuple[bool, str]:
    try:
        j = extract_json(text)
        checks = [
            j.get("billing_tier_mismatch_req") == "req_9a0031",
            int(j.get("billing_prompt_tokens", 0)) == 275120,
            int(j.get("evicted_keys", 0)) == 14820,
            j.get("nginx_status_mismatch_req") == "req_9a0056",
            int(j.get("upstream_status_code", 0)) == 504,
        ]
        if all(checks):
            return True, "all 5 incident fields extracted accurately"
        return False, f"field mismatch: {j}"
    except Exception as e:
        return False, f"json parse error: {e}"


def grade_t5_sql_migration(text: str) -> tuple[bool, str]:
    try:
        j = extract_json(text)
        up_sql = j.get("up_sql", "")
        down_sql = j.get("down_sql", "")
        if not up_sql or not down_sql:
            return False, "missing up_sql or down_sql"
        conn = sqlite3.connect(":memory:")
        conn.executescript("""
            CREATE TABLE api_keys (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
            INSERT INTO api_keys VALUES ('k1', 'u1', 1), ('k2', 'u2', 0);
        """)
        conn.executescript(up_sql)
        # Verify new column rate_limit_rpm exists with default 120 and existing rows preserved
        rows = conn.execute("SELECT id, rate_limit_rpm FROM api_keys ORDER BY id").fetchall()
        if rows != [("k1", 120), ("k2", 120)]:
            return False, f"unexpected rows after up_sql: {rows}"
        # Verify index exists
        idxs = [str(r[1]) for r in conn.execute("PRAGMA index_list('api_keys')").fetchall()]
        if not any("user" in x.lower() for x in idxs):
            return False, f"missing user_id index: {idxs}"
        conn.executescript(down_sql)
        cols = [r[1] for r in conn.execute("PRAGMA table_info('api_keys')").fetchall()]
        if "rate_limit_rpm" in cols:
            return False, f"down_sql did not remove rate_limit_rpm: {cols}"
        rows_after = conn.execute("SELECT id, user_id, active FROM api_keys ORDER BY id").fetchall()
        if rows_after != [("k1", "u1", 1), ("k2", "u2", 0)]:
            return False, f"rows lost after down_sql: {rows_after}"
        return True, "sqlite up_sql + constraint + down_sql rollback all passed"
    except Exception as e:
        return False, f"sqlite migration error: {e}"


def grade_t6_arch_rfc(text: str) -> tuple[bool, str]:
    words = len(re.findall(r"\S+", text))
    checks = {
        "has_6_sections": len(re.findall(r"^##\s+", text, re.M)) >= 6,
        "has_mermaid": "```mermaid" in text.lower(),
        "mentions_272k": "272" in text,
        "mentions_fable_and_astra": ("claude-fable-5-2" in text and "gpt-6.3-astra" in text),
        "mentions_tool_choice_auto": "auto" in text.lower() and "400" in text,
        "mentions_rollback": "rollback" in text.lower(),
        "word_budget_250_to_800": 250 <= words <= 800,
    }
    failed = [k for k, v in checks.items() if not v]
    if not failed:
        return True, f"all 7 RFC constraints passed ({words} words)"
    return False, f"failed rubric items: {failed} ({words} words)"


TASKS = [
    {
        "id": "t1_async_limiter",
        "name": "Async rate limiter (Python exec)",
        "prompt": (
            "Write a Python 3.11+ `RateLimiter` class (output ONLY a single ```python``` block, concise ~45 lines) with:\n"
            "- `__init__(self, rate_per_sec: float, capacity: int)` using `time.monotonic()`\n"
            "- `async def acquire(self, cost: int = 1, timeout: float | None = None) -> bool`\n"
            "Requirements: raise `ValueError` if `cost <= 0` or `cost > capacity`; thread/coroutine safe via `asyncio.Lock`; "
            "return `False` if timeout expires before tokens are available; propagate `asyncio.CancelledError` cleanly without leaking tokens."
        ),
        "grader": grade_t1_async_limiter,
    },
    {
        "id": "t2_sql_ledger",
        "name": "Idempotent SQLite debit (SQLite exec)",
        "prompt": (
            "Write a Python function `debit_idempotent(conn, tx_id: str, user_id: str, amount_cents: int) -> bool` "
            "(output ONLY a single ```python``` block, concise ~30 lines) operating on SQLite tables:\n"
            "`wallets(user_id TEXT PRIMARY KEY, balance_cents INTEGER NOT NULL CHECK(balance_cents >= 0))` and "
            "`ledger(tx_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, amount_cents INTEGER NOT NULL)`.\n"
            "Requirements: raise `ValueError` if `amount_cents <= 0`; if `tx_id` already exists in `ledger`, return `False` without debiting again; "
            "otherwise atomically insert into `ledger` and subtract from `wallets` (raise `ValueError` and roll back if insufficient balance), then commit and return `True`."
        ),
        "grader": grade_t2_sql_ledger,
    },
    {
        "id": "t3_272k_math",
        "name": "272K boundary pricing math (exact JSON)",
        "prompt": (
            "Compute single-request USD costs for uncached input + 4,000 output tokens using:\n"
            "- Astra Official: <=272,000 in = $8/1M in, $40/1M out; >272,000 in (whole request) = $16/1M in, $60/1M out.\n"
            "- Astra APIKO: <=272,000 in = $0.80/1M in, $4.00/1M out; >272,000 in (whole request) = $1.60/1M in, $6.00/1M out.\n"
            "- Fable APIKO (flat): $3.20/1M in, $16.00/1M out.\n"
            "Output ONLY a ```json``` object with exact numeric values (4 decimals, pct_jump 1 decimal): "
            '{"astra_official_272000": ..., "astra_official_272001": ..., "astra_apiko_272000": ..., "astra_apiko_272001": ..., "fable_apiko_272001": ..., "pct_jump": ...}'
        ),
        "grader": grade_t3_272k_math,
    },
    {
        "id": "t4_log_json",
        "name": "Incident log anomaly extraction (exact JSON)",
        "prompt": (
            "Extract the 3 embedded anomalies from this UTC gateway log and output ONLY a ```json``` object with keys:\n"
            '`{"billing_tier_mismatch_req": "...", "billing_prompt_tokens": 0, "evicted_keys": 0, "nginx_status_mismatch_req": "...", "upstream_status_code": 0}`\n\n'
            + build_incident_log()
        ),
        "grader": grade_t4_log_json,
    },
    {
        "id": "t5_sql_migration",
        "name": "Reversible SQLite schema migration (exec)",
        "prompt": (
            "Given SQLite table `api_keys(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1)`, "
            "output ONLY a ```json``` object `{\"up_sql\": \"...\", \"down_sql\": \"...\"}` where:\n"
            "- `up_sql` adds integer column `rate_limit_rpm NOT NULL DEFAULT 120` and creates an index `idx_api_keys_user_id` on `api_keys(user_id)`.\n"
            "- `down_sql` cleanly drops the index and removes `rate_limit_rpm` while preserving all existing rows (`id`, `user_id`, `active`) in SQLite 3.35+."
        ),
        "grader": grade_t5_sql_migration,
    },
    {
        "id": "t6_arch_rfc",
        "name": "Multi-constraint routing RFC (rubric)",
        "prompt": (
            "Write a concise engineering RFC (400–600 words total) for routing production traffic across `claude-fable-5-2` and `gpt-6.3-astra` via one OpenAI-compatible gateway. "
            "Must include: (1) exactly 6 Markdown `##` sections (Context, Routing Policy, Contract Guardrails, Cost Controls, Failure & Rollback, Observability), "
            "(2) a `mermaid` flowchart block, (3) explicit 272K input token threshold rule, (4) handling `claude-fable-5-2` HTTP 400 on forced `tool_choice` by using `auto`, "
            "and (5) single-string `model` rollback triggers."
        ),
        "grader": grade_t6_arch_rfc,
    },
]


def call_one(task: dict, model: str, run_idx: int, effort: str):
    global spent_usd
    with cost_lock:
        if spent_usd >= BUDGET_CAP_USD:
            return {"task_id": task["id"], "model": model, "run": run_idx, "effort": effort, "skipped": True, "reason": "budget_cap"}

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": task["prompt"]}],
        "reasoning_effort": effort,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": 4096,
    }
    req = urllib.request.Request(
        f"{BASE_URL}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": UA, "Authorization": f"Bearer {API_KEY}"},
        method="POST",
    )
    t0 = time.perf_counter()
    ttft = None
    content_parts = []
    usage = finish_reason = None
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            status = resp.status
            for raw in resp:
                if time.perf_counter() - t0 > 130:
                    raise TimeoutError("SSE exceeded 130s")
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                s = line[5:].strip()
                if s == "[DONE]":
                    break
                obj = json.loads(s)
                if obj.get("usage"):
                    usage = obj["usage"]
                ch = (obj.get("choices") or [{}])[0]
                if ch.get("finish_reason"):
                    finish_reason = ch["finish_reason"]
                ct = (ch.get("delta") or {}).get("content") or ""
                if ct and ttft is None:
                    ttft = time.perf_counter() - t0
                if ct:
                    content_parts.append(ct)
        total_s = time.perf_counter() - t0
        content = "".join(content_parts)
        pt = (usage or {}).get("prompt_tokens") or 0
        ct = (usage or {}).get("completion_tokens") or 0
        apiko_cost = (pt / 1e6) * PRICING[model]["in"] + (ct / 1e6) * PRICING[model]["out"]
        official_cost = (pt / 1e6) * OFFICIAL["in"] + (ct / 1e6) * OFFICIAL["out"]
        passed, note = task["grader"](content) if (status == 200 and content) else (False, f"HTTP {status}")
        with cost_lock:
            spent_usd += apiko_cost
        rec = {
            "task_id": task["id"], "task_name": task["name"], "model": model,
            "run": run_idx, "effort": effort, "status": status, "finish_reason": finish_reason,
            "passed": passed, "grade_note": note,
            "ttft_s": round(ttft, 3) if ttft is not None else None,
            "total_s": round(total_s, 3),
            "prompt_tokens": pt, "completion_tokens": ct,
            "apiko_cost_usd": round(apiko_cost, 6),
            "official_cost_usd": round(official_cost, 6),
            "content": content, "error": None,
        }
    except Exception as e:
        rec = {
            "task_id": task["id"], "task_name": task["name"], "model": model,
            "run": run_idx, "effort": effort, "status": getattr(e, "code", 0),
            "passed": False, "grade_note": f"error: {e}",
            "total_s": round(time.perf_counter() - t0, 3),
            "prompt_tokens": 0, "completion_tokens": 0,
            "apiko_cost_usd": 0.0, "official_cost_usd": 0.0,
            "content": "", "error": str(e),
        }
    print(
        f"[{rec['task_id']:16}] {model:16} r{run_idx}({effort:6}) | HTTP {rec['status']} | pass={str(rec['passed']):5} | "
        f"{rec['total_s']:5.1f}s | in={rec['prompt_tokens']:4} out={rec['completion_tokens']:4} | ${rec['apiko_cost_usd']:.5f} | {rec['grade_note'][:50]}",
        flush=True,
    )
    return rec


def main():
    # Schedule 2 × low + 1 × medium per task per model (36 calls total)
    # Run gpt-6.3-astra + claude-fable-5-2 interleaved so budget cap (if ever hit) is balanced
    jobs = []
    for run_idx, effort in [(1, "low"), (2, "low"), (3, "medium")]:
        for t in TASKS:
            for m in ["gpt-6.3-astra", "claude-fable-5-2"]:
                jobs.append((t, m, run_idx, effort))

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(call_one, t, m, r, e) for t, m, r, e in jobs]
        for f in concurrent.futures.as_completed(futs):
            results.append(f.result())

    results.sort(key=lambda x: (x["task_id"], x["model"], x["run"]))
    out_jsonl = OUT_DIR / "eval_6tasks_n3.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # Compute summary
    summary = {"total_apiko_spend_usd": round(sum(r.get("apiko_cost_usd", 0) for r in results), 5), "models": {}}
    for m in ["claude-fable-5-2", "gpt-6.3-astra"]:
        sub = [r for r in results if r["model"] == m and not r.get("skipped")]
        passed = [r for r in sub if r["passed"]]
        tot_apiko = sum(r["apiko_cost_usd"] for r in sub)
        tot_off = sum(r["official_cost_usd"] for r in sub)
        lat = [r["total_s"] for r in sub if r["status"] == 200]
        ttfts = [r["ttft_s"] for r in sub if r.get("ttft_s") is not None]
        summary["models"][m] = {
            "runs": len(sub),
            "passed": len(passed),
            "pass_rate_pct": round(len(passed) / len(sub) * 100, 1) if sub else 0,
            "total_prompt_tokens": sum(r["prompt_tokens"] for r in sub),
            "total_completion_tokens": sum(r["completion_tokens"] for r in sub),
            "total_apiko_usd": round(tot_apiko, 5),
            "total_official_usd": round(tot_off, 5),
            "apiko_cost_per_accepted_usd": round(tot_apiko / len(passed), 5) if passed else None,
            "official_cost_per_accepted_usd": round(tot_off / len(passed), 5) if passed else None,
            "median_total_s": round(statistics.median(lat), 2) if lat else None,
            "min_total_s": round(min(lat), 2) if lat else None,
            "max_total_s": round(max(lat), 2) if lat else None,
            "median_ttft_s": round(statistics.median(ttfts), 2) if ttfts else None,
        }
    (OUT_DIR / "eval_6tasks_n3_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n=== SUMMARY ===")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
