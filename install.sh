#!/bin/bash
# Zizi – installer (beta) for a Mac with Apple silicon.
#
#   curl -fsSL https://zizifamily.com/install.sh | bash
#
# What it does, in order (running it again continues or updates; nothing is deleted):
#   1. checks the Mac: Apple silicon, macOS 15+, memory, free disk; asks which Wikipedia
#      (languages, size, expert collections) and which voice languages the family wants
#   2. Zizi's code in ~/Zizi (git), its Python environment (uv, Python 3.14, requirements.txt)
#   3. Hermes Agent (its official installer, no service of its own) and ffmpeg, then fits it for Zizi
#   4. Ollama in ~/opt/ollama (checked against the release's checksum)
#   5. the services (asks once for the Mac's administrator password)
#   6. the voice (speech recognition and Piper voices) and the language models (~40 GB)
#   7. starts the Wikipedia download in the background (the nightly updater keeps it fresh)
#   8. opens Zizi in the browser with a one-time code: the first parent sets up the family there
#
# Settings for testing: ZIZI_HOME, ZIZI_SOURCE (git URL or folder), ZIZI_BRANCH, ZIZI_TOOLS,
# HERMES_HOME, ZIZI_SKIP_SERVICES=1, ZIZI_SKIP_MODELS=1, ZIZI_SKIP_HERMES=1, ZIZI_SKIP_VOICE=1,
# ZIZI_NO_OPEN=1. Answers without asking: ZIZI_WIKI="sk:maxi en:mini" (or "none"),
# ZIZI_PACKS="health home" (or "none"), ZIZI_VOICE="sk en".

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
    sk:wiki)     echo "Wikipédia offline: v ktorých jazykoch? Napíš skratky oddelené medzerou (sk cs en), alebo 0 pre žiadnu." ;;
    cs:wiki)     echo "Wikipedie offline: v jakých jazycích? Napiš zkratky oddělené mezerou (sk cs en), nebo 0 pro žádnou." ;;
    *:wiki)      echo "Offline Wikipedia: which languages? Type codes separated by spaces (sk cs en), or 0 for none." ;;
    sk:size)     echo "Veľkosť – 1: s obrázkami, 2: bez obrázkov, 3: len úvody článkov" ;;
    cs:size)     echo "Velikost – 1: s obrázky, 2: bez obrázků, 3: jen úvody článků" ;;
    *:size)      echo "Size – 1: with pictures, 2: without pictures, 3: article intros only" ;;
    sk:health)   echo "Odborné zbierky o zdraví, prvej pomoci a krízových situáciách (po anglicky, ~16 GB)? [A/n]" ;;
    cs:health)   echo "Odborné sbírky o zdraví, první pomoci a krizových situacích (anglicky, ~16 GB)? [A/n]" ;;
    *:health)    echo "Expert collections on health, first aid and emergencies (~16 GB)? [Y/n]" ;;
    sk:home)     echo "Zbierky o opravách, domácnosti, záhrade a varení (iFixit a ďalšie, po anglicky, ~12 GB)? [a/N]" ;;
    cs:home)     echo "Sbírky o opravách, domácnosti, zahradě a vaření (iFixit a další, anglicky, ~12 GB)? [a/N]" ;;
    *:home)      echo "Collections on repairs, home, garden and cooking (iFixit and more, ~12 GB)? [y/N]" ;;
    sk:voice)    echo "Hlas: v ktorých jazykoch sa bude so Zizi rozprávať? (sk cs en)" ;;
    cs:voice)    echo "Hlas: v jakých jazycích se bude se Zizi mluvit? (sk cs en)" ;;
    *:voice)     echo "Voice: which languages will the family speak with Zizi? (sk cs en)" ;;
    sk:space)    echo "Na tento výber treba asi ${need_gb} GB, voľných je ${free_gb} GB. Vyber menej alebo uvoľni miesto." ;;
    cs:space)    echo "Na tento výběr je potřeba asi ${need_gb} GB, volných je ${free_gb} GB. Vyber méně nebo uvolni místo." ;;
    *:space)     echo "This choice needs about ${need_gb} GB; ${free_gb} GB are free. Choose less or free up space." ;;
    sk:voicestep) echo "Hlas (rozpoznávanie reči a hlas Zizi)" ;;
    cs:voicestep) echo "Hlas (rozpoznávání řeči a hlas Zizi)" ;;
    *:voicestep) echo "Voice (speech recognition and Zizi's voice)" ;;
    sk:wikistep) echo "Wikipédia sa sťahuje na pozadí; Zizi ju začne používať, keď bude stiahnutá." ;;
    cs:wikistep) echo "Wikipedie se stahuje na pozadí; Zizi ji začne používat, až bude stažená." ;;
    *:wikistep)  echo "Wikipedia is downloading in the background; Zizi uses it once it's complete." ;;
    sk:setupdone) echo "Zizi už je nastavená; otváram ju." ;;
    cs:setupdone) echo "Zizi už je nastavená; otevírám ji." ;;
    *:setupdone) echo "Zizi is already set up; opening it." ;;
  esac
}

step() { printf '\n\033[1;38;5;173m▸ %s\033[0m\n' "$(t "$1")"; }
fail() { printf '\n\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
ask_yes() { local answer; read -r answer </dev/tty || true; [[ "$answer" =~ ^[aAyYjJ] ]]; }
# ask "question" default: the typed answer, or the default when nothing is typed or there is no terminal.
ask() {
  local answer=""
  printf '%s [%s] ' "$1" "$2" >/dev/tty 2>/dev/null || { echo "$2"; return; }
  read -r answer </dev/tty || true
  echo "${answer:-$2}"
}
# Approximate sizes in GB (Kiwix, 2026): Wikipedia per language and size, and the two packs.
wiki_gb() {
  case "$1" in
    sk:maxi) echo 4 ;; sk:nopic) echo 2 ;; sk:mini) echo 1 ;;
    cs:maxi) echo 10 ;; cs:nopic) echo 4 ;; cs:mini) echo 1 ;;
    en:maxi) echo 120 ;; en:nopic) echo 50 ;; en:mini) echo 13 ;;
    *) echo 10 ;;
  esac
}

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

# What the family wants: Wikipedia languages and sizes, expert collections, voice languages.
own="$LANG_FIRST"; [[ "$own" == sk || "$own" == cs ]] || own=en
wiki_default="$own en"; [[ "$own" == en ]] && wiki_default="en"
tty=0; { : >/dev/tty; } 2>/dev/null && tty=1
while true; do
  if [[ -n "${ZIZI_WIKI:-}" ]]; then
    wiki="$ZIZI_WIKI"
  else
    wiki=""
    langs="$(ask "$(t wiki)" "$wiki_default" | tr 'A-Z,' 'a-z ')"
    if [[ "$langs" != 0 ]]; then
      for lang in $langs; do
        [[ "$lang" =~ ^(sk|cs|en)$ ]] || continue
        default=1; [[ "$lang" == en ]] && default=3
        case "$(ask "$lang – $(t size)" "$default")" in 2) size=nopic ;; 3) size=mini ;; *) size=maxi ;; esac
        wiki="$wiki $lang:$size"
      done
    fi
  fi
  [[ "$wiki" == none ]] && wiki=""
  if [[ -n "${ZIZI_PACKS:-}" ]]; then
    packs="$ZIZI_PACKS"; [[ "$packs" == none ]] && packs=""
  else
    packs=""
    [[ "$(ask "$(t health)" a)" =~ ^[aAyYjJ] ]] && packs="health"
    [[ "$(ask "$(t home)" n)" =~ ^[aAyYjJ] ]] && packs="$packs home"
  fi
  voice="${ZIZI_VOICE:-$(ask "$(t voice)" "$own")}"
  voice="$(echo "$voice" | tr 'A-Z,' 'a-z ')"
  need_gb=$NEED_GB_DISK
  for item in $wiki; do need_gb=$(( need_gb + $(wiki_gb "$item") )); done
  [[ " $packs " == *" health "* ]] && need_gb=$(( need_gb + 16 ))
  [[ " $packs " == *" home "* ]] && need_gb=$(( need_gb + 12 ))
  (( free_gb >= need_gb )) && break
  [[ -z "${ZIZI_WIKI:-}${ZIZI_PACKS:-}" ]] && (( tty )) || fail "$(t space)"
  printf '%s\n' "$(t space)" >/dev/tty
done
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
# shellcheck disable=SC2086
"$PY" -m zizi_wiki.update --choose $wiki --packs $packs >/dev/null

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

# ---------- voice ----------
if [[ "${ZIZI_SKIP_VOICE:-0}" != 1 && -n "$voice" ]]; then
  step voicestep
  stock=0
  for lang in $voice; do
    [[ "$lang" =~ ^(sk|cs|en|pl|hu|de)$ ]] || continue
    "$PY" -c "import sys; from zizi_app.voice import ensure_voice; ensure_voice(sys.argv[1])" "$lang"
    if [[ "$lang" == sk ]]; then "$PY" deploy/convert_whisper.py; else stock=1; fi
  done
  if (( stock )); then
    "$PY" -c "from huggingface_hub import snapshot_download as s; s('mlx-community/whisper-large-v3-mlx')" >/dev/null
  fi
fi

# ---------- Wikipedia, in the background ----------
if [[ -n "$wiki$packs" && "${ZIZI_SKIP_SERVICES:-0}" != 1 ]]; then
  sudo launchctl kickstart system/sk.zizi.wiki-update 2>/dev/null || true
  printf '\n%s\n' "$(t wikistep)"
fi

# ---------- 8. the family sets Zizi up in the browser ----------
if url="$("$PY" -m zizi_core.setup 2>/dev/null)"; then
  printf '\n\033[1;32m✓ %s\033[0m\n  %s\n\n' "$(t done)" "$url"
else
  url="http://localhost:8770/"
  printf '\n\033[1;32m✓ %s\033[0m\n  %s\n\n' "$(t setupdone)" "$url"
fi
[[ "${ZIZI_NO_OPEN:-0}" == 1 ]] || open "$url"
