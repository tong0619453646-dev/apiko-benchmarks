# Claude Fable 5.2 vs Claude Opus 5.5 — Public APIKO Gateway Benchmark Archive (2026-12-19)

Reproducible raw logs and scripts backing the comparison article at [apiko.app/blog/claude-fable-5-2-vs-claude-opus-5-5](https://apiko.app/blog/claude-fable-5-2-vs-claude-opus-5-5).

## Environment & Methodology
- **Date**: `2026-12-19`
- **Gateway**: `https://api.apiko.app/v1` (OpenAI `/v1/chat/completions` & Anthropic `/v1/messages`)
- **Models**: `claude-fable-5-2`, `claude-opus-5-5`
- **Published APIKO rates (2026-12-19)**:
  - `claude-fable-5-2`: `$3.20` input / `$16.00` output / `$0.08` cache read per 1M tokens
  - `claude-opus-5-5`: `$0.899914508122` input / `$4.49957254061` output / `$0.0449957254061` cache read per 1M tokens
- **Cost formula**: Calculated directly from reported `usage` tokens × published APIKO rates above (no hidden retries; all truncated/error responses preserved).

## Files
- `compat-matrix.jsonl`: 22-case dual-protocol compatibility matrix (11 cases × 2 models: SSE streaming, `reasoning_effort`, `tools` 2-turn `auto`, forced `tool_choice`, strict `json_schema`, `temperature`, `thinking: disabled`, 5-minute Prompt Caching).
- `same-prompt-bench.jsonl`: 3-task streaming replay (`effort: low`, `max_tokens: 4096`, `n = 1` per task; 6 rows total `$0.35258`).
- `medium-probe.jsonl`: 2 extra `effort: medium` probes on T1 (`max_tokens: 4096`).
- `max-tokens-probe.jsonl`: Non-streaming `max_tokens=1024` dual-protocol control probe (confirms strict `1024` capping on both `/v1/chat/completions` and `/v1/messages` for non-streaming calls).
- `auto-graded-eval.jsonl`: `n = 3` auto-graded Python `IdempotentLedger` coding benchmark (6 hidden assertions, `effort: low`, `max_tokens: 8192`). Both models passed 3/3 (100%); Cost per Accepted Task on APIKO: `$0.00726` (`claude-opus-5-5`) vs `$0.01897` (`claude-fable-5-2`).
- `run_replay.py`, `run_bench_low.py`, `run_deep_eval.py`: Exact execution and grading scripts.

## Privacy & Disclosure
APIKO operates the gateway measured in these logs and sells both models. All API keys and local paths have been stripped prior to publication.
