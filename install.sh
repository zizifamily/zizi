#!/bin/bash
# Zizi – installer (beta) for a Mac with Apple silicon.
#
#   curl -fsSL https://zizifamily.com/install.sh | bash
#
# What it does, in order (running it again continues or updates; nothing is deleted):
#   1. checks the Mac: Apple silicon, macOS 15+, memory, free disk
#   2. Zizi's code in ~/Zizi (git), its Python environment (uv, Python 3.14, requirements.txt)
#   3. Hermes Agent (its official installer, no service of its own) and ffmpeg, then fits it for Zizi
#   4. Ollama in ~/opt/ollama (checked against the release's checksum)
#   5. the services (asks once for the Mac's administrator password)
#   6. the language models (~40 GB; this takes a while)
#   7. opens Zizi in the browser with a one-time code: the first parent sets up the family there
#
# Settings for testing: ZIZI_HOME, ZIZI_SOURCE (git URL or folder), ZIZI_BRANCH, ZIZI_TOOLS,
# HERMES_HOME, ZIZI_SKIP_SERVICES=1, ZIZI_SKIP_MODELS=1, ZIZI_SKIP_HERMES=1, ZIZI_NO_OPEN=1.

set -euo pipefail

ZIZI_HOME="${ZIZI_HOME:-$HOME/Zizi}"
ZIZI_SOURCE="${ZIZI_SOURCE:-https://github.com/zizifamily/zizi.git}"
ZIZI_BRANCH="${ZIZI_BRANCH:-main}"
ZIZI_TOOLS="${ZIZI_TOOLS:-$HOME/opt}"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
OLLAMA_VERSION="0.40.22"
MODELS="qwen4:35b-a3b-nvfp4 qwen3.5:4b"
NEED_GB_RAM=64
NEED_GB_DISK=60
export ZIZI_TOOLS HERMES_HOME

# ---------- texts: Slovak, Czech or English, after the Mac's language ----------
LANG_FIRST="$(defaults read -g AppleLanguages 2>/dev/null | sed -n '2p' | tr -d ' ",' | cut -c1-2 || true)"
t() {
  case "$LANG_FIRST:$1" in
    sk:start)    echo "Inštalujem Zizi. Potrvá to asi hodinu, väčšinu času sa sťahujú jazykové modely." ;;
    cs:start)    echo "Instaluji Zizi. Potrvá to asi hodinu, většinu času se stahují jazykové modely." ;;
    *:start)     echo "Installing Zizi. It takes about an hour, mostly downloading the language models." ;;
    sk:check)    echo "Kontrolujem Mac" ;;           cs:check) echo "Kontroluji Mac" ;;         *:check) echo "Checking the Mac" ;;
    sk:code)     echo "Kód Zizi" ;;                  cs:code) echo "Kód Zizi" ;;                *:code) echo "Zizi's code" ;;
    sk:python)   echo "Prostredie Pythonu" ;;        cs:python) echo "Prostředí Pythonu" ;;     *:python) echo "Python environment" ;;
    sk:hermes)   echo "Agent Hermes" ;;              cs:hermes) echo "Agent Hermes" ;;          *:hermes) echo "Hermes Agent" ;;
    sk:ollama)   echo "Ollama" ;;                    cs:ollama) echo "Ollama" ;;                *:ollama) echo "Ollama" ;;
    sk:services) echo "Služby (Mac sa spýta na heslo správcu)" ;;
    cs:services) echo "Služby (Mac se zeptá na heslo správce)" ;;
    *:services)  echo "Services (the Mac asks for the administrator password)" ;;
    sk:models)   echo "Jazykové modely (~40 GB)" ;;  cs:models) echo "Jazykové modely (~40 GB)" ;; *:models) echo "Language models (~40 GB)" ;;
    sk:done)     echo "Hotovo! Zizi sa otvára v prehliadači. Ak nie, otvor túto adresu:" ;;
    cs:done)     echo "Hotovo! Zizi se otevírá v prohlížeči. Pokud ne, otevři tuto adresu:" ;;
    *:done)      echo "Done! Zizi is opening in your browser. If it doesn't, open this address:" ;;
    sk:arm)      echo "Zizi potrebuje Mac s čipom Apple (M1 alebo novší)." ;;
    cs:arm)      echo "Zizi potřebuje Mac s čipem Apple (M1 nebo novější)." ;;
    *:arm)       echo "Zizi needs a Mac with Apple silicon (M1 or newer)." ;;
    sk:macos)    echo "Zizi potrebuje macOS 15 alebo novší." ;;
    cs:macos)    echo "Zizi potřebuje macOS 15 nebo novější." ;;
    *:macos)     echo "Zizi needs macOS 15 or newer." ;;
    sk:ram)      echo "Tento Mac má menej ako ${NEED_GB_RAM} GB pamäte; Zizi bude pomalá alebo sa model nezmestí. Pokračovať? [a/N]" ;;
    cs:ram)      echo "Tento Mac má méně než ${NEED_GB_RAM} GB paměti; Zizi bude pomalá nebo se model nevejde. Pokračovat? [a/N]" ;;
    *:ram)       echo "This Mac has less than ${NEED_GB_RAM} GB of memory; Zizi will be slow or the model won't fit. Continue? [y/N]" ;;
    sk:disk)     echo "Na disku treba aspoň ${NEED_GB_DISK} GB voľného miesta." ;;
    cs:disk)     echo "Na disku je potřeba aspoň ${NEED_GB_DISK} GB volného místa." ;;
    *:disk)      echo "Zizi needs at least ${NEED_GB_DISK} GB of free disk space." ;;
    sk:root)     echo "Nespúšťaj inštaláciu cez sudo; o heslo sa spýta sama." ;;
    cs:root)     echo "Nespouštěj instalaci přes sudo; o heslo se zeptá sama." ;;
    *:root)      echo "Don't run the installer with sudo; it asks for the password itself." ;;
    sk:git)      echo "Mac doinštaluje vývojárske nástroje (git). Po ich inštalácii spusti tento príkaz znova." ;;
    cs:git)      echo "Mac doinstaluje vývojářské nástroje (git). Po jejich instalaci spusť tento příkaz znovu." ;;
    *:git)       echo "The Mac is installing its developer tools (git). Run this command again once they're installed." ;;
    sk:setupdone) echo "Zizi už je nastavená; otváram ju." ;;
    cs:setupdone) echo "Zizi už je nastavená; otevírám ji." ;;
    *:setupdone) echo "Zizi is already set up; opening it." ;;
  esac
}

step() { printf '\n\033[1;38;5;173m▸ %s\033[0m\n' "$(t "$1")"; }
fail() { printf '\n\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
ask_yes() { local answer; read -r answer </dev/tty || true; [[ "$answer" =~ ^[aAyYjJ] ]]; }

printf '\n\033[1m%s\033[0m\n' "$(t start)"

# ---------- 1. the Mac ----------
step check
[[ "$(id -u)" != 0 ]] || fail "$(t root)"
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] || fail "$(t arm)"
[[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 15 ]] || fail "$(t macos)"
ram_gb=$(( $(sysctl -n hw.memsize) / 1073741824 ))
if (( ram_gb < NEED_GB_RAM )); then
  printf '%s ' "$(t ram)"; ask_yes || exit 1
fi
mkdir -p "$ZIZI_TOOLS"
free_gb=$(df -g "$ZIZI_TOOLS" | awk 'NR==2 {print $4}')
(( free_gb >= NEED_GB_DISK )) || fail "$(t disk)"
if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install >/dev/null 2>&1 || true
  fail "$(t git)"
fi

# ---------- 2. code and Python ----------
step code
if [[ -d "$ZIZI_HOME/.git" ]]; then
  git -C "$ZIZI_HOME" pull --ff-only --quiet
else
  git clone --quiet --branch "$ZIZI_BRANCH" "$ZIZI_SOURCE" "$ZIZI_HOME"
fi
cd "$ZIZI_HOME"

step python
UV="$ZIZI_TOOLS/uv/uv"
if [[ ! -x "$UV" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$ZIZI_TOOLS/uv" UV_NO_MODIFY_PATH=1 sh >/dev/null
fi
[[ -x .venv/bin/python ]] || "$UV" venv --quiet --python 3.14 .venv
"$UV" pip install --quiet --python .venv/bin/python -r requirements.txt
PY="$ZIZI_HOME/.venv/bin/python"

# ---------- 3. Hermes ----------
step hermes
if [[ "${ZIZI_SKIP_HERMES:-0}" != 1 ]]; then
  if [[ ! -x "$HOME/.local/bin/hermes" ]]; then
    curl -fsSL https://hermes-agent.nousresearch.com/install.sh \
      | bash -s -- --non-interactive --skip-browser --no-gateway-service
  fi
  ls -d "$HERMES_HOME"/tools/ffmpeg-* >/dev/null 2>&1 || "$HOME/.local/bin/hermes" pm install ffmpeg
fi
"$PY" deploy/configure_hermes.py

# ---------- 4. Ollama ----------
step ollama
OLLAMA_DIR="$ZIZI_TOOLS/ollama/v$OLLAMA_VERSION"
if [[ ! -x "$OLLAMA_DIR/ollama" ]]; then
  tmp="$(mktemp -d)"
  base="https://github.com/ollama/ollama/releases/download/v$OLLAMA_VERSION"
  curl -fsSL -o "$tmp/ollama-darwin.tgz" "$base/ollama-darwin.tgz"
  curl -fsSL -o "$tmp/sha256sum.txt" "$base/sha256sum.txt"
  want="$(awk '/ollama-darwin.tgz$/ {print $1}' "$tmp/sha256sum.txt")"
  have="$(shasum -a 256 "$tmp/ollama-darwin.tgz" | awk '{print $1}')"
  [[ -n "$want" && "$want" == "$have" ]] || fail "Ollama: checksum mismatch"
  mkdir -p "$OLLAMA_DIR"
  tar -xzf "$tmp/ollama-darwin.tgz" -C "$OLLAMA_DIR"
  rm -rf "$tmp"
fi
ln -sfn "$OLLAMA_DIR" "$ZIZI_TOOLS/ollama/current"
OLLAMA="$ZIZI_TOOLS/ollama/current/ollama"

# ---------- 5. services ----------
if [[ "${ZIZI_SKIP_SERVICES:-0}" != 1 ]]; then
  step services
  out="$(mktemp -d)"
  "$PY" deploy/render.py "$out" --code "$ZIZI_HOME" --data "$ZIZI_HOME/data" --tools "$ZIZI_TOOLS" \
    --hermes-home "$HERMES_HOME" >/dev/null
  sudo -v
  for plist in "$out"/*.plist; do
    label="$(basename "$plist" .plist)"
    sudo launchctl bootout "system/$label" 2>/dev/null || true
    sudo install -m 644 -o root -g wheel "$plist" "/Library/LaunchDaemons/$label.plist"
    sudo launchctl bootstrap system "/Library/LaunchDaemons/$label.plist"
  done
  rm -rf "$out"
fi

# ---------- 6. models ----------
if [[ "${ZIZI_SKIP_MODELS:-0}" != 1 ]]; then
  step models
  for _ in $(seq 30); do "$OLLAMA" list >/dev/null 2>&1 && break; sleep 2; done
  for model in $MODELS; do "$OLLAMA" pull "$model"; done
  "$OLLAMA" create zizi-qwen4-35b-a3b -f ollama/zizi-qwen4-35b-a3b.Modelfile >/dev/null
  "$OLLAMA" create zizi-qwen3.5-4b -f ollama/zizi-qwen3.5-4b.Modelfile >/dev/null
fi

# ---------- 7. the family sets Zizi up in the browser ----------
if url="$("$PY" -m zizi_core.setup 2>/dev/null)"; then
  printf '\n\033[1;32m✓ %s\033[0m\n  %s\n\n' "$(t done)" "$url"
else
  url="http://localhost:8770/"
  printf '\n\033[1;32m✓ %s\033[0m\n  %s\n\n' "$(t setupdone)" "$url"
fi
[[ "${ZIZI_NO_OPEN:-0}" == 1 ]] || open "$url"
