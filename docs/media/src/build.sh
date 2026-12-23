#!/bin/sh
# Rebuild the README's pictures: `docs/media/src/build.sh [demo|pictures]` (both, without an argument).
# demo needs vhs, ttyd, ffmpeg, drift, and `asbuilt` on PATH, which should be this checkout's; pictures need Chrome.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=$(dirname "$here")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

demo() {
  DEMO_BIN=$(dirname "$(command -v asbuilt)")
  DEMO_DIR="$tmp/shop"
  export DEMO_BIN DEMO_DIR
  mkdir -p "$DEMO_DIR/src/shop" "$DEMO_DIR/docs/vault/Modules"
  cd "$DEMO_DIR"
  git init -q -b main .
  git config user.name Demo
  git config user.email demo@example.com
  printf '*.old\n' > .gitignore
  cat > src/shop/sessions.py <<'PY'
import time

SESSIONS = {}


def refresh_session(token, ttl=900):
    """Keep a signed-in customer's session alive."""
    user, _ = SESSIONS[token]
    SESSIONS[token] = (user, time.time() + ttl)
    return user
PY
  cat > docs/vault/Modules/Sessions.md <<'MD'
# Sessions

`refresh_session` keeps a customer signed in for 15 minutes after their last request.
MD
  asbuilt init --vault docs/vault --no-claude --no-agents-block > /dev/null
  git add -A
  git commit -qm "The shop, and a note" > /dev/null
  cd "$tmp"
  vhs "$here/demo.tape"
  # One palette for the whole recording: small, and the text stays sharp.
  ffmpeg -v error -y -i demo.gif -vf "fps=10,split[a][b];[a]palettegen=max_colors=64:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" "$out/demo.gif"
}

shot() {  # shot <page> <width> <height> <picture>
  "${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}" --headless=new --disable-gpu --hide-scrollbars \
    --user-data-dir="$tmp/chrome" --force-device-scale-factor=2 --default-background-color=00000000 \
    --window-size="$2,$3" --screenshot="$out/$4" "file://$here/$1" 2> /dev/null
}

pictures() {
  shot wordmark.html 520 132 wordmark.png
  shot how-it-works.html 1000 430 how-it-works.png
}

case "${1:-all}" in
  demo) demo ;;
  pictures) pictures ;;
  all) demo; pictures ;;
esac
