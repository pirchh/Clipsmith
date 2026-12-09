#!/usr/bin/env bash
# Usage: ./clip.sh <file-or-url> [options]   (see README for options)
cd "$(dirname "$0")" && exec .venv/bin/python -m clipper "$@"
