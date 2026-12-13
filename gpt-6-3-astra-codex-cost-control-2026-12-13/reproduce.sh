#!/usr/bin/env bash
# Reproducible Codex CLI 2-turn prompt caching & profile smoke test against APIKO.
# Requires: codex-cli >= 0.160.0 and APIKO_API_KEY exported in your environment.
set -euo pipefail

: "${APIKO_API_KEY:?Please export APIKO_API_KEY before running}"

TMP_CFG="$(mktemp)"
trap 'rm -f "$TMP_CFG"' EXIT

cat > "$TMP_CFG" <<'TOML'
model = "gpt-6.3-astra"
model_provider = "apiko"
model_reasoning_effort = "low"
model_auto_compact_token_limit = 220000

[model_providers.apiko]
name = "APIKO"
base_url = "https://api.apiko.app/v1"
env_key = "APIKO_API_KEY"
wire_api = "responses"

[profiles.fast]
model = "gpt-6.2-sol"
model_reasoning_effort = "low"
TOML

echo "=== Turn 1 (cold start, gpt-6.3-astra) ==="
codex exec --strict-config --config "$TMP_CFG" --sandbox read-only --json \
  "Remember token ALPHA-9042 and reply with exactly: TURN1_OK" | tee codex_turn1.jsonl

THREAD_ID="$(grep -m1 '"thread_id"' codex_turn1.jsonl | sed -E 's/.*"thread_id":"([^"]+)".*/\1/')"
echo "=== Turn 2 (resume $THREAD_ID) ==="
codex exec resume "$THREAD_ID" --strict-config --config "$TMP_CFG" --json \
  "What token did I ask you to remember? Reply with only the token." | tee codex_turn2.jsonl

echo "=== Fast profile smoke test (gpt-6.2-sol) ==="
codex exec --strict-config --config "$TMP_CFG" -p fast --sandbox read-only \
  "Reply with exactly: CODEX_SOL_OK"
