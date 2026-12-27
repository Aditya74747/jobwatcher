#!/usr/bin/env bash
# All checks before a push: the tests in three groups side by side, and ruff. No network is used by the tests.
# Run from anywhere: bash scripts/check.sh   The last line says ALL GREEN or NOT GREEN.
cd "$(dirname "$0")/.." || exit 1
export JOBWATCHER_NTFY_TOPIC=x PYTHONUTF8=1
out=$(mktemp -d); trap 'rm -rf "$out"' EXIT
main=() early=() late=()
for f in tests/test_*.py; do
    case "$f" in
        tests/test_jobwatcher.py) main+=("$f") ;;
        tests/test_[a-i]*.py | tests/test_job_*.py) early+=("$f") ;;
        *) late+=("$f") ;;
    esac
done
uv run --quiet pytest -q "${main[@]}" >"$out/1" 2>&1 & a=$!
uv run --quiet pytest -q "${early[@]}" >"$out/2" 2>&1 & b=$!
uv run --quiet pytest -q "${late[@]}" >"$out/3" 2>&1 & c=$!
bad=0
wait $a || bad=1; wait $b || bad=1; wait $c || bad=1
uvx ruff check src tests scripts --select F,E9,B >"$out/4" 2>&1 || bad=1
for n in 1 2 3 4; do tail -n 12 "$out/$n"; done
[ $bad = 0 ] && echo "ALL GREEN" || { echo "NOT GREEN"; exit 1; }
