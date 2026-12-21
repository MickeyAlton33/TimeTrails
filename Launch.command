#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
if [[ ! -x .venv/bin/python || ! -f node_modules/three/build/three.module.js ]]; then ./setup.command; fi
exec .venv/bin/python run.py studio --open
