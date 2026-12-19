# GPT-6.3 Astra vs GPT-6.2 Sol — APIKO Gateway Replay Archive (2026-12-19)

Raw, unedited replay artifacts backing the comparison guide at [https://apiko.app/blog/gpt-6-3-astra-vs-gpt-6-2-sol](https://apiko.app/blog/gpt-6-3-astra-vs-gpt-6-2-sol).

## Scope & Methodology

- **Execution date:** 2026-12-19 (UTC+8)
- **Endpoint:** `https://api.apiko.app/v1` (`/chat/completions` and `/responses`)
- **Models tested:** `gpt-6.3-astra`, `gpt-6.2-sol`
- **Total requests archived:** **54 HTTP requests** (zero failures dropped; all `400` and `502` responses are preserved verbatim):
  1. `compat_2026-12-19.jsonl` — 42 compatibility matrix checks (`effort=None/none/minimal/low/medium/high/xhigh/max/ultra`, plain + tools + 2-turn tool loops across both endpoints).
  2. `tiered_bench_2026-12-19.jsonl` — 4 mode probes (`service_tier: "ultrafast"`, `reasoning.mode: "pro"`) + 6 streaming SSE tiered runs (`T1_easy_json_extract` at `low`, `T2_medium_code_fix` at `medium`, `T3_hard_arch_rca` at `high`, `n = 1` per model per task).
  3. `router_demo_2026-12-19.json` — 2 live verification calls for the Python two-model router snippet.
- **Cost accounting note:** Per-call costs in `tiered_bench_2026-12-19.jsonl` are computed from returned `usage.prompt_tokens` and `usage.completion_tokens` (which **already include** `reasoning_tokens`) multiplied by the published APIKO rates in `pricing_snapshot_2026-12-19.json`, not wallet ledger exports.
- **HTTP 200 caveat:** For `service_tier: "ultrafast"` on `gpt-6.3-astra` and `reasoning_effort: "none"`/`"minimal"` on `gpt-6.2-sol`, HTTP `200` proves only that the gateway accepted the request, not that the unsupported mode executed upstream.
- **Not verified in this archive:** Native audio (`input_audio`), `video_read`, persistent reasoning (`deadline: "24h"`), and `>272K` long-context billing.
