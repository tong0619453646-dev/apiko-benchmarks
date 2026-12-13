# GPT-6.3 Astra Codex Cost Control — Replay & Compatibility Archive (2026-12-13)

Redacted raw logs and reproduction script backing [GPT-6.3 Astra Cost in Codex: Caching, 272K Cliff & Routing](https://apiko.app/blog/gpt-6-3-astra-codex-cost-control) on APIKO (`https://api.apiko.app/v1`).

## Test Environment

- **Date**: 2026-12-13 UTC
- **Client**: `codex-cli 0.160.0` (`--strict-config`, `--sandbox read-only`)
- **Endpoint**: `https://api.apiko.app/v1/responses` (`wire_api = "responses"`)
- **Models**: `gpt-6.3-astra` (primary) and `gpt-6.2-sol` (`-p fast` profile)
- **Redaction**: Local workspace path in CLI stderr logs replaced with `/path/to/workspace`; no API keys or account identifiers included.

## Included Artifacts

| File | Description | Key Observed Result |
| --- | --- | --- |
| `codex_turn1.jsonl` | Turn 1 cold-start Codex CLI `--json` event log (`gpt-6.3-astra`) | `input_tokens: 20187`, `cached_input_tokens: 7296` (36.1%), `cache_write_input_tokens: 0`, `output_tokens: 7` |
| `codex_turn2.jsonl` | Turn 2 `codex exec resume` `--json` event log (same thread) | `input_tokens: 40402`, `cached_input_tokens: 23808` (58.9%), `cache_write_input_tokens: 0`, `output_tokens: 16` |
| `codex_astra_stderr.log` | Codex CLI smoke test stderr (`gpt-6.3-astra`) | Shows `Model metadata for gpt-6.3-astra not found` fallback warning and `CODEX_ASTRA_OK` |
| `codex_sol_stderr.log` | Codex CLI `-p fast` profile smoke test (`gpt-6.2-sol`) | Verifies profile switching and `CODEX_SOL_OK` |
| `gateway_replay.jsonl` | Direct `/v1/responses` probes (`reasoning.effort` tiers, short-prompt cache baseline, triage comparison, `tools: [{"type":"clock"}]` probe) | `effort: none/low/medium/high` HTTP 200; invalid tier HTTP 400; `clock` tool HTTP 503 (`service_unavailable`) |
| `gateway_probe2.jsonl` | Follow-up probes (`effort: xhigh`, `prompt_cache_retention`, `background: true`, `clock` tool re-check) | `effort: xhigh` HTTP 200 (`reasoning_tokens: 10`); `clock` tool consistently HTTP 503 |
| `reproduce.sh` | Standalone bash script to reproduce the 2-turn Codex CLI test | Uses `$APIKO_API_KEY` and `--strict-config` |

## Scope & Limitations

- These logs verify **Codex CLI custom-provider compatibility, 2-turn prompt caching behavior, and parameter pass-through** on `https://api.apiko.app/v1`.
- The 10-turn cost table in the companion article is fixed token-mix arithmetic based on published rates as of 2026-12-13, not a 10-turn production billing trace.
- Persistent mode (`tools: [{"type": "clock"}]`) returned HTTP 503 on APIKO in both probes and is **not** recommended through APIKO; use OpenAI Direct for Persistent mode workloads.

## 2026-12-14 Follow-up: OpenAI Direct vs APIKO Controlled Probes (`openai_direct_vs_apiko_2026-12-14.jsonl`)

21 clean request/response records comparing `https://api.openai.com/v1/responses` (OpenAI Direct) and `https://api.apiko.app/v1/responses` (APIKO) on `gpt-6.3-astra`:

- **272K boundary verification**:
  - OpenAI Direct: `271,748` input + `6` output (HTTP `200`, `9,089ms`, `cache_write_tokens: 271,745` at 30m TTL) vs `272,949` input + `6` output (HTTP `200`, `9,055ms`, `cache_write_tokens: 272,946` at 30m TTL).
  - APIKO: `271,760` input + `6` output (HTTP `200`, `9,788ms`, `cache_write_tokens: 0`) vs `272,963` input + `6` output (HTTP `200`, `6,892ms`, `cache_write_tokens: 0`).
- **5-turn ~20K shared prefix caching**:
  - OpenAI Direct: 5/5 turns returned `cached_tokens: 0` with `cache_write_tokens: 20,150` (`ttl_30m_tokens`); a separate 3-turn run placing ~19.3K tokens in `instructions` with `prompt_cache_key` returned `cached_tokens: 0, cache_write_tokens: 0`.
  - APIKO: Turns 2, 4, and 5 hit `20,096 / 20,162` (**99.7%** cached, `cache_write_tokens: 0`); Turn 1 was cold (`0%`) and Turn 3 dropped to `0%`, illustrating real turn-to-turn routing variance.
- **Persistent mode (`reasoning.experimental.persistent.deadline: "24h"` + `tools: [{"type": "clock"}]`)**:
  - OpenAI Direct: HTTP `200` (`3,692ms`, `input_tokens: 286`, `output_tokens: 32`, `reasoning_tokens: 32`).
  - APIKO: HTTP `503` (`3,177ms`, `service_unavailable`, error reported refund).
- **Reasoning effort on identical Go concurrency bug (`openai_direct`)**:
  - `low`: `89` output (`0` reasoning, `3,683ms`); `medium`: `86` output (`0` reasoning, `4,937ms`); `high`: `170` output (`92` reasoning, `4,621ms`).
