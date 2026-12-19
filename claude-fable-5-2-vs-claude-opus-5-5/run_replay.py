#!/usr/bin/env python3
"""APIKO gateway replay: Claude Fable 5.2 vs Claude Opus 5.5.
Tests:
1. Compatibility matrix across OpenAI /v1/chat/completions and Anthropic /v1/messages
   (streaming SSE, effort/reasoning_effort, tools auto/required/any, thinking disabled,
    temperature, strict json_schema, prompt caching).
2. Same-prompt benchmark across 3 realistic engineering/writing tasks x 2 runs each
   at matched effort ("medium") via streaming SSE to measure TTFT, total latency,
   output tok/s, actual tokens, and exact APIKO cost.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE_URL = "https://api.apiko.app/v1"
OUT_DIR = os.path.dirname(os.path.abspath(__file__))
UA = "apiko-replay/2026-12-19"

MODELS = ["claude-fable-5-2", "claude-opus-5-5"]

# Exact APIKO public rates as of 2026-12-19
RATES = {
    "claude-fable-5-2": {"in": 3.20, "out": 16.00, "cache_read": 0.08},
    "claude-opus-5-5": {"in": 0.899914508122, "out": 4.49957254061, "cache_read": 0.0449957254061},
}

API_KEY = os.environ["APIKO_API_KEY"]


def post_json(path, payload, headers_extra=None, timeout=120):
    url = BASE_URL + path
    headers = {
        "Content-Type": "application/json",
        "User-Agent": UA,
    }
    if path.startswith("/messages"):
        headers["x-api-key"] = API_KEY
        headers["anthropic-version"] = "2023-06-01"
    else:
        headers["Authorization"] = f"Bearer {API_KEY}"
    if headers_extra:
        headers.update(headers_extra)

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            elapsed = time.perf_counter() - t0
            try:
                body = json.loads(raw)
            except Exception:
                body = {"_raw": raw[:1000]}
            return resp.status, elapsed, body
    except urllib.error.HTTPError as e:
        elapsed = time.perf_counter() - t0
        raw = e.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"_raw": raw[:1000]}
        return e.code, elapsed, body
    except Exception as e:
        elapsed = time.perf_counter() - t0
        return -1, elapsed, {"error": str(e)}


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
                "usage": usage,
                "content_len": len("".join(content_parts)),
                "reasoning_len": len("".join(reasoning_parts)),
                "content_preview": "".join(content_parts)[:400],
            }
    except urllib.error.HTTPError as e:
        total = time.perf_counter() - t0
        raw = e.read().decode("utf-8", errors="replace")
        return e.code, {"total_s": round(total, 3), "error": raw[:500]}
    except Exception as e:
        total = time.perf_counter() - t0
        return -1, {"total_s": round(total, 3), "error": str(e)}


def post_stream_anthropic(payload, timeout=120):
    url = BASE_URL + "/messages"
    headers = {
        "Content-Type": "application/json",
        "x-api-key": API_KEY,
        "anthropic-version": "2023-06-01",
        "User-Agent": UA,
    }
    payload = dict(payload)
    payload["stream"] = True
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    t0 = time.perf_counter()
    ttft = None
    text_parts = []
    thinking_seen = False
    usage = {}
    events = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                try:
                    evt = json.loads(data_str)
                except Exception:
                    continue
                events += 1
                etype = evt.get("type")
                if etype == "message_start":
                    u = (evt.get("message") or {}).get("usage") or {}
                    usage.update(u)
                elif etype == "content_block_delta":
                    delta = evt.get("delta") or {}
                    if delta.get("type") == "thinking_delta":
                        thinking_seen = True
                        if ttft is None:
                            ttft = time.perf_counter() - t0
                    elif delta.get("type") == "text_delta":
                        if ttft is None:
                            ttft = time.perf_counter() - t0
                        text_parts.append(delta.get("text") or "")
                elif etype == "message_delta":
                    u = evt.get("usage") or {}
                    usage.update(u)
            total = time.perf_counter() - t0
            return status, {
                "ttft_s": round(ttft, 3) if ttft is not None else None,
                "total_s": round(total, 3),
                "events": events,
                "thinking_seen": thinking_seen,
                "usage": usage,
                "text_preview": "".join(text_parts)[:200],
            }
    except urllib.error.HTTPError as e:
        total = time.perf_counter() - t0
        return e.code, {"total_s": round(total, 3), "error": e.read().decode("utf-8", errors="replace")[:500]}
    except Exception as e:
        total = time.perf_counter() - t0
        return -1, {"total_s": round(total, 3), "error": str(e)}


def calc_cost(model, prompt_tokens, completion_tokens, cached_tokens=0):
    r = RATES[model]
    fresh_in = max(0, (prompt_tokens or 0) - (cached_tokens or 0))
    return (fresh_in * r["in"] + (cached_tokens or 0) * r["cache_read"] + (completion_tokens or 0) * r["out"]) / 1_000_000


def run_compat():
    out_path = os.path.join(OUT_DIR, "compat-matrix.jsonl")
    records = []
    tool_openai = [{
        "type": "function",
        "function": {
            "name": "get_price",
            "description": "Look up token price for a model",
            "parameters": {
                "type": "object",
                "properties": {"model_id": {"type": "string"}},
                "required": ["model_id"],
            },
        },
    }]
    tool_anthropic = [{
        "name": "get_price",
        "description": "Look up token price for a model",
        "input_schema": {
            "type": "object",
            "properties": {"model_id": {"type": "string"}},
            "required": ["model_id"],
        },
    }]

    # ~1300-token deterministic prefix for prompt caching test (>1024 tokens)
    cache_prefix = (
        "You are an API gateway billing auditor reviewing deterministic settlement rules. "
        + " ".join([f"Rule-{i:03d}: Requests must preserve idempotency_key, settle quota atomically, and log prompt_tokens and completion_tokens without mutating prior turns." for i in range(1, 75)])
    )

    for model in MODELS:
        # 1. OpenAI basic non-stream
        st, el, body = post_json("/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
            "max_tokens": 256,
            "reasoning_effort": "low",
        })
        records.append({"model": model, "endpoint": "openai", "case": "basic_low", "status": st, "elapsed_s": round(el, 3), "usage": body.get("usage"), "preview": str(((body.get("choices") or [{}])[0].get("message") or {}).get("content", ""))[:120], "err": body.get("error")})

        # 2. OpenAI stream SSE
        st, info = post_stream_openai({
            "model": model,
            "messages": [{"role": "user", "content": "Reply with three short bullet points on HTTP 429 retry."}],
            "max_tokens": 512,
            "reasoning_effort": "low",
        })
        records.append({"model": model, "endpoint": "openai", "case": "stream_sse_low", "status": st, **info})

        # 3. OpenAI invalid reasoning_effort
        st, el, body = post_json("/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "Say OK"}],
            "max_tokens": 128,
            "reasoning_effort": "bogus_level",
        })
        records.append({"model": model, "endpoint": "openai", "case": "invalid_effort", "status": st, "elapsed_s": round(el, 3), "err": body.get("error") or body.get("_raw")})

        # 4. OpenAI temperature param (docs say omit temperature)
        st, el, body = post_json("/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "Say OK"}],
            "max_tokens": 256,
            "temperature": 0.7,
            "reasoning_effort": "low",
        })
        records.append({"model": model, "endpoint": "openai", "case": "temperature_0.7", "status": st, "elapsed_s": round(el, 3), "usage": body.get("usage"), "err": body.get("error")})

        # 5. OpenAI tool_choice: auto (two-turn roundtrip)
        st1, el1, b1 = post_json("/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "Use get_price to check claude-opus-5-5."}],
            "tools": tool_openai,
            "tool_choice": "auto",
            "max_tokens": 512,
            "reasoning_effort": "low",
        })
        tc_ok = False
        st2 = None
        if st1 == 200:
            msg = ((b1.get("choices") or [{}])[0].get("message") or {})
            tcs = msg.get("tool_calls") or []
            if tcs:
                tc_id = tcs[0]["id"]
                st2, el2, b2 = post_json("/chat/completions", {
                    "model": model,
                    "messages": [
                        {"role": "user", "content": "Use get_price to check claude-opus-5-5."},
                        msg,
                        {"role": "tool", "tool_call_id": tc_id, "content": json.dumps({"input": 0.90, "output": 4.50})},
                    ],
                    "tools": tool_openai,
                    "tool_choice": "auto",
                    "max_tokens": 512,
                    "reasoning_effort": "low",
                })
                tc_ok = (st2 == 200)
        records.append({"model": model, "endpoint": "openai", "case": "tools_auto_2turn", "status": st1, "turn2_status": st2, "roundtrip_ok": tc_ok, "err": b1.get("error")})

        # 6. OpenAI tool_choice: required (forced tool use -> docs say 400)
        st, el, body = post_json("/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "Check claude-opus-5-5 price."}],
            "tools": tool_openai,
            "tool_choice": "required",
            "max_tokens": 512,
            "reasoning_effort": "low",
        })
        records.append({"model": model, "endpoint": "openai", "case": "tools_required", "status": st, "elapsed_s": round(el, 3), "err": body.get("error")})

        # 7. OpenAI strict json_schema
        st, el, body = post_json("/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "Return JSON with model='test' and ok=true."}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "status_check",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {"model": {"type": "string"}, "ok": {"type": "boolean"}},
                        "required": ["model", "ok"],
                        "additionalProperties": False,
                    },
                },
            },
            "max_tokens": 512,
            "reasoning_effort": "low",
        })
        records.append({"model": model, "endpoint": "openai", "case": "strict_json_schema", "status": st, "elapsed_s": round(el, 3), "preview": str(((body.get("choices") or [{}])[0].get("message") or {}).get("content", ""))[:120], "err": body.get("error")})

        # 8. Anthropic /v1/messages stream + adaptive thinking + effort low
        st, info = post_stream_anthropic({
            "model": model,
            "max_tokens": 512,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": "low"},
            "messages": [{"role": "user", "content": "Reply with one sentence defining idempotency."}],
        })
        records.append({"model": model, "endpoint": "anthropic", "case": "messages_stream_adaptive_low", "status": st, **info})

        # 9. Anthropic /v1/messages thinking disabled (docs say 400)
        st, el, body = post_json("/messages", {
            "model": model,
            "max_tokens": 256,
            "thinking": {"type": "disabled"},
            "messages": [{"role": "user", "content": "Say OK"}],
        })
        records.append({"model": model, "endpoint": "anthropic", "case": "messages_thinking_disabled", "status": st, "elapsed_s": round(el, 3), "err": body.get("error")})

        # 10. Anthropic /v1/messages forced tool_choice: any (docs say 400)
        st, el, body = post_json("/messages", {
            "model": model,
            "max_tokens": 512,
            "tools": tool_anthropic,
            "tool_choice": {"type": "any"},
            "messages": [{"role": "user", "content": "Check claude-opus-5-5 price."}],
        })
        records.append({"model": model, "endpoint": "anthropic", "case": "messages_tool_choice_any", "status": st, "elapsed_s": round(el, 3), "err": body.get("error")})

        # 11. Anthropic /v1/messages prompt caching (2 consecutive calls)
        cache_payload_1 = {
            "model": model,
            "max_tokens": 256,
            "output_config": {"effort": "low"},
            "system": [{"type": "text", "text": cache_prefix, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": "Which rule number comes right after Rule-040? Answer in 3 words."}],
        }
        st_c1, el_c1, b_c1 = post_json("/messages", cache_payload_1)
        time.sleep(1.5)
        cache_payload_2 = {
            "model": model,
            "max_tokens": 256,
            "output_config": {"effort": "low"},
            "system": [{"type": "text", "text": cache_prefix, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": "Which rule number comes right after Rule-050? Answer in 3 words."}],
        }
        st_c2, el_c2, b_c2 = post_json("/messages", cache_payload_2)
        records.append({
            "model": model, "endpoint": "anthropic", "case": "messages_prompt_cache",
            "status_1": st_c1, "usage_1": b_c1.get("usage"),
            "status_2": st_c2, "usage_2": b_c2.get("usage"),
            "err_1": b_c1.get("error"), "err_2": b_c2.get("error"),
        })

    with open(out_path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Compat matrix done: {len(records)} records -> {out_path}")
    for r in records:
        print(f"  {r['model']:18s} | {r['endpoint']:9s} | {r['case']:28s} | status={r.get('status') or r.get('status_1')}")
    return records


def run_benchmark():
    out_path = os.path.join(OUT_DIR, "same-prompt-bench.jsonl")
    tasks = [
        {
            "id": "T1_refactor",
            "name": "Multi-file TypeScript Billing Refactor",
            "prompt": (
                "Refactor the following two TypeScript snippets into a clean 3-file module layout "
                "(types.ts, ledger.ts, settle.ts) that prevents double-charging under concurrent retries "
                "and handles partial refunds cleanly. Provide the complete refactored code for all three files "
                "plus 3 concise vitest unit tests covering idempotent retry, concurrent race, and refund cap.\n\n"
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
                "Keep the response crisp, structured with clear headings, and under 550 words."
            ),
        },
        {
            "id": "T3_longform",
            "name": "Technical Memo Writing & Style Control",
            "prompt": (
                "Write a 450-to-550-word engineering decision memo addressed to a Staff Backend team explaining "
                "when to keep a $4/$20 flagship model as the default and when to escalate specific workflows to an "
                "$8/$40 reasoning flagship. Hard constraints: (1) open with a 3-sentence TL;DR, (2) include exactly "
                "3 numbered decision gates with concrete measurable metrics, (3) avoid all marketing clichés "
                "(no 'game-changer', 'seamless', 'unlock', 'in today\\'s landscape', or 'in conclusion'), and "
                "(4) end with a 4-item rollback checklist."
            ),
        },
    ]

    records = []
    total_cost = 0.0
    for task in tasks:
        for run_idx in (1, 2):
            for model in MODELS:
                st, info = post_stream_openai({
                    "model": model,
                    "messages": [{"role": "user", "content": task["prompt"]}],
                    "max_tokens": 4096,
                    "reasoning_effort": "medium",
                }, timeout=180)
                u = info.get("usage") or {}
                pt = u.get("prompt_tokens") or 0
                ct = u.get("completion_tokens") or 0
                cost = calc_cost(model, pt, ct, 0)
                total_cost += cost
                tps = round(ct / info["total_s"], 1) if (ct and info.get("total_s")) else None
                rec = {
                    "task_id": task["id"],
                    "task_name": task["name"],
                    "run": run_idx,
                    "model": model,
                    "effort": "medium",
                    "status": st,
                    "ttft_any_s": info.get("ttft_any_s"),
                    "ttft_content_s": info.get("ttft_content_s"),
                    "total_s": info.get("total_s"),
                    "prompt_tokens": pt,
                    "completion_tokens": ct,
                    "tok_per_s": tps,
                    "cost_apiko_usd": round(cost, 6),
                    "content_len": info.get("content_len"),
                    "reasoning_len": info.get("reasoning_len"),
                    "error": info.get("error"),
                }
                records.append(rec)
                print(
                    f"  {task['id']} r{run_idx} | {model:17s} | st={st} | "
                    f"TTFT={rec['ttft_content_s']}s (any={rec['ttft_any_s']}s) | "
                    f"total={rec['total_s']}s | in={pt} out={ct} | {tps} tok/s | ${cost:.5f}",
                    flush=True,
                )

    with open(out_path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Benchmark done: {len(records)} runs, total APIKO cost=${total_cost:.4f} -> {out_path}")
    return records


if __name__ == "__main__":
    os.makedirs(OUT_DIR, exist_ok=True)
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode in ("all", "compat"):
        run_compat()
    if mode in ("all", "bench"):
        run_benchmark()
