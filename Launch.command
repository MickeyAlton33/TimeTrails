#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
if [[ ! -x .venv/bin/python || ! -f node_modules/three/build/three.module.js ]]; then ./setup.command; fi
movie="${1:-}"
if [[ -z "$movie" ]]; then
  movie=$(osascript -e 'POSIX path of (choose file with prompt "Select a movie for Time Trails" of type {"public.movie"})') || exit 0
fi
mode=$(osascript -e 'button returned of (display dialog "What should leave a trail? The player will use up to 12 seconds from the start." with title "Time Trails" buttons {"People", "Moving objects", "Auto"} default button "Auto")') || exit 0
case "$mode" in
  People) mode=person ;;
  "Moving objects") mode=motion ;;
  *) mode=auto ;;
esac
.venv/bin/python run.py prepare "$movie" --mode "$mode"
exec .venv/bin/python run.py serve --open
