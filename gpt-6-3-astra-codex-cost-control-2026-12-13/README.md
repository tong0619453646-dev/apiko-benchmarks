# GPT-6.3 Astra Codex Cost Control — Replay & Compatibility Archive (2026-12-13)

Redacted raw logs and reproduction script backing [GPT-6.3 Astra Cost in Codex: Caching, 272K Cliff & Routing](https://apiko.app/blog/gpt-6-3-astra-codex-cost-control) on APIKO (`https://apiko.app/v1`).

## Test Environment

- **Date**: 2026-12-13 UTC
- **Client**: `codex-cli 0.160.0` (`--strict-config`, `--sandbox read-only`)
- **Endpoint**: `https://apiko.app/v1/responses` (`wire_api = "responses"`)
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

- These logs verify **Codex CLI custom-provider compatibility, 2-turn prompt caching behavior, and parameter pass-through** on `https://apiko.app/v1`.
- The 10-turn cost table in the companion article is fixed token-mix arithmetic based on published rates as of 2026-12-13, not a 10-turn production billing trace.
- Persistent mode (`tools: [{"type": "clock"}]`) returned HTTP 503 on APIKO in both probes and is **not** recommended through APIKO; use OpenAI Direct for Persistent mode workloads.
