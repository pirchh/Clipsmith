#!/usr/bin/env bash
# Start the Clipsmith website (Mac/Linux):  ./web.sh
cd "$(dirname "$0")" && exec .venv/bin/python -m clipper.web "$@"
