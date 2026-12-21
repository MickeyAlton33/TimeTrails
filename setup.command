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
if [[ "${TIME_TRAILS_MANUAL:-0}" != 1 ]]; then
  if ! uv pip install --python .venv/bin/python -r requirements-click.txt || ! .venv/bin/python -m art.weights; then
    echo "Click mode needs model files. You can use Outline now and retry setup later."
  fi
fi
npm ci --ignore-scripts --no-audit --no-fund
if [[ ! -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]]; then
  echo "Install Google Chrome to enable film exports."
fi
if [[ "$(uname -s)" == Darwin ]] && command -v swiftc >/dev/null; then
  .venv/bin/python -m art.macos || echo "You can open the editor with Launch.command."
fi
echo "Time Trails is ready. Open Time Trails.app or Launch.command."
