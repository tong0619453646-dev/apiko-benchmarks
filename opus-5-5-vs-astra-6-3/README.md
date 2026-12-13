# Claude Opus 5.5 vs GPT-6.3 Astra — Raw Evidence & Reproducibility Kit

Companion evidence package for [Opus 5.5 vs Astra 6.3 on apiko.app](https://apiko.app/blog/opus-5-5-vs-astra-6-3).

## Files

| File | Description |
|---|---|
| `prompt.txt` | Exact Python `RateLimiter` coding prompt sent to both models |
| `test_rate_limiter.py` | 11-assertion hidden test suite executed against every model response |
| `run_benchmark.py` | Standalone reproduction script (`APIKO_API_KEY` env var) |
| `compat_2026-12-13.jsonl` | All 39 gateway compatibility requests across `/v1/chat/completions`, `/v1/responses`, `/v1/messages` |
| `same_task_2026-12-13.jsonl` | Raw streaming latency, TTFT, token usage, and pass/fail logs for all 14 coding runs |
| `coding_results.csv` | Tabular CSV summary of the 14 coding runs |
| `cliff_272k_2026-12-14.jsonl` | Live >272K input-token probes (`gpt-6.3-astra` at 198,769 & 277,029 tokens; `claude-opus-5-5` at 354,337 tokens) |
| `pricing_snapshot_2026-12-13.json` | Official vendor + APIKO pricing snapshot verified on 2026-12-13 |

## Key Notes

- All runs were executed sequentially via Python 3 `urllib` against `https://api.apiko.app`.
- No API keys, credentials, or internal routing details are included.
