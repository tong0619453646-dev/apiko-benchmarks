#!/usr/bin/env python3
"""APIKO gateway compatibility matrix + streaming same-task replay for
claude-opus-5-5 vs gpt-6.3-astra.

Reads runtime/credentials/apiko-test.key (never printed).
Saves raw summaries to outputs/claude-opus-5-5-vs-gpt-6-3-astra-2026-12-13/replay/.
"""

import json
import pathlib
import re
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import os
OUT_DIR = pathlib.Path("./results")
OUT_DIR.mkdir(parents=True, exist_ok=True)
KEY = os.environ["APIKO_API_KEY"]
BASE = "https://api.apiko.app"
UA = "apiko-article-replay/1.0"

TOOL_PARAMS = {
    "type": "object",
    "properties": {"city": {"type": "string"}},
    "required": ["city"],
}
TOOL_CC = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get current weather for a city",
        "parameters": TOOL_PARAMS,
    },
}
TOOL_R = {
    "type": "function",
    "name": "get_weather",
    "description": "Get current weather for a city",
    "parameters": TOOL_PARAMS,
}
TOOL_ANTH = {
    "name": "get_weather",
    "description": "Get current weather for a city",
    "input_schema": TOOL_PARAMS,
}
TOOL_RESULT = '{"city": "Tokyo", "temp_c": 14, "sky": "clear"}'


def post_json(path: str, body: dict, anthropic: bool = False):
    headers = {
        "Content-Type": "application/json",
        "User-Agent": UA,
    }
    if anthropic:
        headers["x-api-key"] = KEY
        headers["anthropic-version"] = "2023-06-01"
    else:
        headers["Authorization"] = f"Bearer {KEY}"
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(), method="POST", headers=headers)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read().decode()), round(time.perf_counter() - t0, 2)
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            raw = json.loads(raw)
        except ValueError:
            pass
        return e.code, raw, round(time.perf_counter() - t0, 2)
    except Exception as e:
        return 0, {"exception": str(e)}, round(time.perf_counter() - t0, 2)


def post_stream_chat(body: dict):
    """Streaming /v1/chat/completions to measure TTFT (first content or reasoning token) and total time."""
    body = dict(body)
    body["stream"] = True
    body["stream_options"] = {"include_usage": True}
    headers = {
        "Authorization": f"Bearer {KEY}",
        "Content-Type": "application/json",
        "User-Agent": UA,
    }
    req = urllib.request.Request(BASE + "/v1/chat/completions", json.dumps(body).encode(), method="POST", headers=headers)
    t0 = time.perf_counter()
    ttft_any = None
    ttft_content = None
    content_parts = []
    reasoning_parts = []
    usage = None
    model_ret = None
    finish_reason = None
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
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
                if ev.get("model"):
                    model_ret = ev["model"]
                if ev.get("usage"):
                    usage = ev["usage"]
                choices = ev.get("choices") or []
                if choices:
                    c0 = choices[0]
                    if c0.get("finish_reason"):
                        finish_reason = c0["finish_reason"]
                    delta = c0.get("delta") or {}
                    rc = delta.get("reasoning_content") or delta.get("reasoning")
                    ct = delta.get("content")
                    if rc:
                        if ttft_any is None:
                            ttft_any = round(time.perf_counter() - t0, 3)
                        reasoning_parts.append(rc)
                    if ct:
                        if ttft_any is None:
                            ttft_any = round(time.perf_counter() - t0, 3)
                        if ttft_content is None:
                            ttft_content = round(time.perf_counter() - t0, 3)
                        content_parts.append(ct)
            total = round(time.perf_counter() - t0, 3)
            return 200, {
                "model": model_ret,
                "ttft_any_s": ttft_any,
                "ttft_content_s": ttft_content,
                "total_s": total,
                "content": "".join(content_parts),
                "reasoning_chars": sum(len(x) for x in reasoning_parts),
                "finish_reason": finish_reason,
                "usage": usage,
            }
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        return e.code, {"error": raw[:400], "total_s": round(time.perf_counter() - t0, 3)}
    except Exception as e:
        return 0, {"error": str(e), "total_s": round(time.perf_counter() - t0, 3)}


def summarize(path: str, status: int, body):
    if status != 200:
        return {"error": body if isinstance(body, str) else body.get("error", body)}
    if path == "/v1/chat/completions":
        m = body["choices"][0]["message"]
        return {
            "model": body.get("model"),
            "content": (m.get("content") or "")[:160],
            "tool_calls": [tc["function"]["name"] + tc["function"]["arguments"] for tc in (m.get("tool_calls") or [])],
            "finish": body["choices"][0].get("finish_reason"),
            "usage": body.get("usage"),
        }
    if path == "/v1/responses":
        out = body.get("output", [])
        return {
            "model": body.get("model"),
            "types": [o.get("type") for o in out],
            "text": "".join(c.get("text", "") for o in out if o.get("type") == "message" for c in o.get("content", []))[:160],
            "calls": [o.get("name", "") + o.get("arguments", "") for o in out if o.get("type") == "function_call"],
            "usage": body.get("usage"),
        }
    if path == "/v1/messages":
        blocks = body.get("content", [])
        return {
            "model": body.get("model"),
            "block_types": [b.get("type") for b in blocks],
            "text": "".join(b.get("text", "") for b in blocks if b.get("type") == "text")[:160],
            "tool_uses": [b.get("name", "") + json.dumps(b.get("input", {})) for b in blocks if b.get("type") == "tool_use"],
            "stop_reason": body.get("stop_reason"),
            "usage": body.get("usage"),
        }
    return body


def run_compat():
    out_file = OUT_DIR / "compat_2026-12-13.jsonl"
    if out_file.exists():
        out_file.unlink()

    def log(model, case, path, status, resp, secs):
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "model": model,
            "case": case,
            "path": path,
            "status": status,
            "secs": secs,
            "summary": summarize(path, status, resp),
        }
        with out_file.open("a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"[compat] {status} {model:16s} {path:20s} {case:32s} ({secs}s)")

    # 1. OpenAI Chat Completions matrix for BOTH models
    for model in ["claude-opus-5-5", "gpt-6.3-astra"]:
        for eff in [None, "none", "low", "medium", "high", "xhigh", "max", "ultra"]:
            body = {
                "model": model,
                "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
                "max_completion_tokens": 2000,
            }
            if eff is not None:
                body["reasoning_effort"] = eff
            s, r, t = post_json("/v1/chat/completions", body)
            log(model, f"chat plain effort={eff}", "/v1/chat/completions", s, r, t)

        # temperature test on chat completions
        s, r, t = post_json("/v1/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
            "temperature": 0.2,
            "max_completion_tokens": 2000,
        })
        log(model, "chat temp=0.2", "/v1/chat/completions", s, r, t)

        # structured output (json_schema) on chat completions
        s, r, t = post_json("/v1/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "Return JSON with status ok and score 42."}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "probe",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {"status": {"type": "string"}, "score": {"type": "integer"}},
                        "required": ["status", "score"],
                        "additionalProperties": False,
                    },
                },
            },
            "max_completion_tokens": 2000,
        })
        log(model, "chat json_schema", "/v1/chat/completions", s, r, t)

        # Chat tool loop (2 turns)
        msgs = [{"role": "user", "content": "What is the weather in Tokyo right now? Use the tool."}]
        s, r, t = post_json("/v1/chat/completions", {
            "model": model, "messages": msgs, "tools": [TOOL_CC], "reasoning_effort": "medium", "max_completion_tokens": 2000
        })
        log(model, "chat tool loop turn1", "/v1/chat/completions", s, r, t)
        if s == 200 and r["choices"][0]["message"].get("tool_calls"):
            m = r["choices"][0]["message"]
            msgs2 = msgs + [m, {"role": "tool", "tool_call_id": m["tool_calls"][0]["id"], "content": TOOL_RESULT}]
            s2, r2, t2 = post_json("/v1/chat/completions", {
                "model": model, "messages": msgs2, "tools": [TOOL_CC], "reasoning_effort": "medium", "max_completion_tokens": 2000
            })
            log(model, "chat tool loop turn2", "/v1/chat/completions", s2, r2, t2)

    # 2. Responses API for gpt-6.3-astra (and test if claude-opus-5-5 supports /v1/responses)
    for model in ["gpt-6.3-astra", "claude-opus-5-5"]:
        for eff in [None, "none", "low", "medium"]:
            body = {"model": model, "input": "Reply with exactly: OK", "max_output_tokens": 2000}
            if eff is not None:
                body["reasoning"] = {"effort": eff}
            s, r, t = post_json("/v1/responses", body)
            log(model, f"responses plain effort={eff}", "/v1/responses", s, r, t)

    # Responses 2-turn tool loop for gpt-6.3-astra
    history = [{"role": "user", "content": "What is the weather in Tokyo right now? Use the tool."}]
    s, r, t = post_json("/v1/responses", {
        "model": "gpt-6.3-astra", "input": history, "tools": [TOOL_R], "reasoning": {"effort": "medium"}, "max_output_tokens": 2000
    })
    log("gpt-6.3-astra", "responses tool loop turn1", "/v1/responses", s, r, t)
    if s == 200:
        calls = [o for o in r.get("output", []) if o.get("type") == "function_call"]
        if calls:
            history2 = history + [calls[0], {"type": "function_call_output", "call_id": calls[0]["call_id"], "output": TOOL_RESULT}]
            s2, r2, t2 = post_json("/v1/responses", {
                "model": "gpt-6.3-astra", "input": history2, "tools": [TOOL_R], "reasoning": {"effort": "medium"}, "max_output_tokens": 2000
            })
            log("gpt-6.3-astra", "responses tool loop turn2", "/v1/responses", s2, r2, t2)

    # 3. Native Anthropic /v1/messages for claude-opus-5-5
    anth_cases = [
        ("messages default", {"model": "claude-opus-5-5", "max_tokens": 2000, "messages": [{"role": "user", "content": "Reply with exactly: OK"}]}),
        ("messages thinking=disabled", {"model": "claude-opus-5-5", "max_tokens": 2000, "thinking": {"type": "disabled"}, "messages": [{"role": "user", "content": "Reply with exactly: OK"}]}),
        ("messages thinking=enabled budget", {"model": "claude-opus-5-5", "max_tokens": 2048, "thinking": {"type": "enabled", "budget_tokens": 1024}, "messages": [{"role": "user", "content": "Reply with exactly: OK"}]}),
        ("messages adaptive effort=low", {"model": "claude-opus-5-5", "max_tokens": 2000, "thinking": {"type": "adaptive"}, "output_config": {"effort": "low"}, "messages": [{"role": "user", "content": "Reply with exactly: OK"}]}),
        ("messages tool_choice=any", {"model": "claude-opus-5-5", "max_tokens": 2000, "tools": [TOOL_ANTH], "tool_choice": {"type": "any"}, "messages": [{"role": "user", "content": "What is the weather in Tokyo?"}]}),
    ]
    for case, body in anth_cases:
        s, r, t = post_json("/v1/messages", body, anthropic=True)
        log("claude-opus-5-5", case, "/v1/messages", s, r, t)


CODING_PROMPT = """Write a self-contained Python 3 module implementing a sliding-window rate limiter class `RateLimiter(max_requests: int, window_seconds: float)`.

Requirements:
1. Method `allow(key: str, now: float) -> bool`: returns True if the request at timestamp `now` is allowed and records it; returns False otherwise without recording it.
2. A request recorded at timestamp `t` expires when `now - t >= window_seconds` (strictly sliding window, boundary inclusive for expiry).
3. Method `retry_after(key: str, now: float) -> float`: returns `0.0` if a request at `now` would be allowed right now; otherwise returns the exact positive float seconds until the next request would be allowed (without mutating state).
4. Raise `ValueError` in `__init__` if `max_requests <= 0` or `window_seconds <= 0`.
5. Include 5 `assert` tests under `if __name__ == "__main__":`.

Output ONLY a single ```python code block with no extra prose."""

HIDDEN_TESTS = """
rl = RateLimiter(2, 10.0)
assert rl.allow("u1", 0.0) is True
assert rl.allow("u1", 4.0) is True
assert rl.allow("u1", 5.0) is False
assert abs(rl.retry_after("u1", 5.0) - 5.0) < 1e-9
assert rl.allow("u1", 10.0) is True  # t=0.0 expired at 10.0
assert rl.allow("u1", 10.0) is False
assert abs(rl.retry_after("u1", 10.0) - 4.0) < 1e-9
assert rl.retry_after("u2", 10.0) == 0.0
assert rl.allow("u2", 10.0) is True
try:
    RateLimiter(0, 1.0)
    assert False, "expected ValueError"
except ValueError:
    pass
try:
    RateLimiter(1, 0.0)
    assert False, "expected ValueError"
except ValueError:
    pass
print("HIDDEN_PASS")
"""


def grade_code(content: str):
    m = re.search(r"```python\s*(.*?)```", content, re.S)
    code = m.group(1) if m else content
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(code)
        fname = f.name
    own_ok = False
    hidden_ok = False
    err = ""
    try:
        r1 = subprocess.run([sys.executable, fname], capture_output=True, text=True, timeout=10)
        own_ok = r1.returncode == 0
        if not own_ok:
            err = f"own: {r1.stderr.strip()[:200]}"
    except Exception as e:
        err = f"own exc: {e}"
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f2:
        f2.write(code + "\n\n" + HIDDEN_TESTS)
        fname2 = f2.name
    try:
        r2 = subprocess.run([sys.executable, fname2], capture_output=True, text=True, timeout=10)
        hidden_ok = r2.returncode == 0 and "HIDDEN_PASS" in r2.stdout
        if not hidden_ok:
            err += f" | hidden: {r2.stderr.strip()[:200]}"
    except Exception as e:
        err += f" | hidden exc: {e}"
    pathlib.Path(fname).unlink(missing_ok=True)
    pathlib.Path(fname2).unlink(missing_ok=True)
    return own_ok, hidden_ok, err.strip()


def run_same_task():
    out_file = OUT_DIR / "same_task_2026-12-13.jsonl"
    if out_file.exists():
        out_file.unlink()

    # 3 runs each at medium, plus 2 runs each at low and high for effort scaling
    plan = [
        ("medium", 3),
        ("low", 2),
        ("high", 2),
    ]
    for effort, n_runs in plan:
        for model in ["claude-opus-5-5", "gpt-6.3-astra"]:
            for i in range(1, n_runs + 1):
                s, res = post_stream_chat({
                    "model": model,
                    "messages": [{"role": "user", "content": CODING_PROMPT}],
                    "reasoning_effort": effort,
                    "max_completion_tokens": 6000,
                })
                own_ok, hidden_ok, err = (False, False, "")
                if s == 200:
                    own_ok, hidden_ok, err = grade_code(res["content"])
                rec = {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "model": model,
                    "effort": effort,
                    "run": i,
                    "status": s,
                    "ttft_any_s": res.get("ttft_any_s"),
                    "ttft_content_s": res.get("ttft_content_s"),
                    "total_s": res.get("total_s"),
                    "reasoning_chars": res.get("reasoning_chars"),
                    "content_chars": len(res.get("content", "")),
                    "finish_reason": res.get("finish_reason"),
                    "usage": res.get("usage"),
                    "own_tests_ok": own_ok,
                    "hidden_tests_ok": hidden_ok,
                    "grade_err": err,
                }
                with out_file.open("a") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                u = res.get("usage") or {}
                print(f"[task] {s} {model:16s} eff={effort:6s} #{i} ttft_c={res.get('ttft_content_s')}s total={res.get('total_s')}s in={u.get('prompt_tokens')} out={u.get('completion_tokens')} own={own_ok} hid={hidden_ok}")


if __name__ == "__main__":
    run_compat()
    run_same_task()
    print("ALL DONE")
