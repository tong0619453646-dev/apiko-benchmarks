# Claude Fable 5.2 vs GPT 6.3 Astra — APIKO Gateway Benchmark Archive (2026-12-18)

Reproducible raw logs, prompts, automated graders, and compatibility matrix backing [apiko.app/blog/claude-fable-5-2-vs-gpt-6-3-astra](https://apiko.app/blog/claude-fable-5-2-vs-gpt-6-3-astra).

## Files
- `compat_2026-12-18.jsonl`: 17-case API compatibility matrix (6 shared `/v1/chat/completions` checks × 2 models + 3 `/v1/messages` + 2 `/v1/responses`).
- `eval_6tasks_n3_2026-12-18.jsonl`: 36-run (6 tasks × 2 models × 3 runs: 2× `low` + 1× `medium`, `max_tokens=4096`) raw responses, server-reported token counts, latencies, and automated grading verdicts.
- `summary_2026-12-18.json`: Aggregated pass rate, cost per accepted task, median & range latencies.
- `pricing_snapshot_2026-12-18.json`: Official list rates and APIKO live rates verified on `2026-12-18`.
- `prompts.json`: Exact prompts used for all 6 tasks.
- `run_benchmark.py`: Standalone Python 3.11+ reproduction script (`APIKO_API_KEY=... python3 run_benchmark.py`).

## Headline Results (2026-12-18, 36 runs total)
| Model | Automated Pass Rate | Total Prompt / Completion Tokens | Median Total Time (Min–Max) | Median TTFT | Official Cost / Accepted | APIKO Cost / Accepted |
|---|---:|---:|---:|---:|---:|---:|
| `claude-fable-5-2` | 18/18 (100%) | 15,003 / 24,154 | 10.25s (4.5–62.2s) | 10.13s | $0.06034 | $0.02414 |
| `gpt-6.3-astra` | 18/18 (100%) | 10,128 / 5,835 | 17.23s (6.3–38.2s) | 6.35s | $0.01747 | $0.00175 |

*Disclosure: APIKO operates the gateway tested in this archive and sells both models.*
