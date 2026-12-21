#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
for tool in uv node npm ffmpeg ffprobe; do
  if ! command -v "$tool" >/dev/null; then
    echo "Missing $tool. Install the prerequisites listed in README.md."
    exit 1
  fi
done
if [[ ! -x .venv/bin/python ]]; then uv venv --python 3.12 .venv; fi
uv pip install --python .venv/bin/python -r requirements.txt
npm ci --ignore-scripts --no-audit --no-fund
if [[ ! -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]]; then
  echo "Install Google Chrome to enable film exports."
fi
echo "Time Trails is ready. Double-click Launch.command to begin."
