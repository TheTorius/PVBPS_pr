#!/bin/sh
exec ./.venv/bin/python -m scanner --c2-endpoint "$SCANNER_C2_ENDPOINT" "$@"