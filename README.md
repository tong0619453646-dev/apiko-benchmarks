# APIKO Model Benchmarks & Gateway Compatibility Logs

Public, reproducible scripts, prompts, grading suites, and raw sanitized JSONL/CSV logs behind technical model comparisons published on [apiko.app/blog](https://apiko.app/blog).

## Published Studies

- [`opus-5-5-vs-astra-6-3/`](./opus-5-5-vs-astra-6-3/) — Claude Opus 5.5 vs GPT-6.3 Astra (2026-12-13/14): 39-request multi-endpoint compatibility matrix, 14-run streaming coding replay (`low`/`medium`/`high`), and live >272K context probes. Article: [apiko.app/blog/opus-5-5-vs-astra-6-3](https://apiko.app/blog/opus-5-5-vs-astra-6-3).

## Reproducing

```bash
export APIKO_API_KEY="sk-..."
python3 opus-5-5-vs-astra-6-3/run_benchmark.py
```

*Disclosure: APIKO operates the unified API gateway tested in these benchmarks.*

- [gpt-6-3-astra-codex-cost-control-2026-12-13](./gpt-6-3-astra-codex-cost-control-2026-12-13/) — Codex CLI 0.160.0 2-turn prompt caching logs, profile routing smoke tests, and `/v1/responses` compatibility probes for `gpt-6.3-astra` on APIKO.
