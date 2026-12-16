#!/bin/sh
# End-to-end acceptance test through a real Hermes + Ollama: remember -> recall in a new
# session -> update -> forget. Every step is checked in the database, never by trusting
# what the model says. Usage: tests/e2e_hermes.sh [rounds]
set -u
cd "$(dirname "$0")/.." || exit 1
PY="${ZIZI_PY:-$HOME/.hermes/tools/python-3.14.7+20260901-darwin-arm64/bin/python3}"
ROUNDS="${1:-1}"
pass=0; fail=0

live() { "$PY" -m zizi_core.admin facts | grep -c "$1"; }
ask() { (cd "$HOME" && hermes -z "$1" 2>&1 | tail -3 | tr '\n' ' '); echo; }
check() {
    if [ "$2" = "$3" ]; then pass=$((pass + 1)); echo "  OK   $1"
    else fail=$((fail + 1)); echo "  FAIL $1 (expected $3, got $2)"; fi
}

for round in $(seq 1 "$ROUNDS"); do
    echo "== round $round"
    ask "Zapamätaj si: testovací pes rodiny sa volá Fifo."
    check "remember stored" "$(live 'Fifo')" 1

    answer=$(ask "Ako sa volá testovací pes našej rodiny?")
    echo "  > $answer"
    check "recall in new session" "$(echo "$answer" | grep -ci 'fifo' | tr -d ' ' | sed 's/[1-9][0-9]*/1/')" 1

    ask "Oprav v pamäti fakt o testovacom psovi: už sa nevolá Fifo, ale Bimbo."
    check "update: new text" "$(live 'Bimbo')" 1
    check "update: old text gone" "$(live 'Fifo')" 0

    ask "Vymaž z pamäti fakt o testovacom psovi Bimbo."
    check "forget" "$(live 'Bimbo')" 0

    # Leave no test residue for the next round.
    "$PY" - <<'EOF'
import zizi_core as z
c = z.connect()
c.execute("UPDATE facts SET deleted_at = datetime('now') WHERE deleted_at IS NULL AND (text LIKE '%Fifo%' OR text LIKE '%Bimbo%')")
EOF
done
echo "== passed $pass, failed $fail"
[ "$fail" -eq 0 ]
