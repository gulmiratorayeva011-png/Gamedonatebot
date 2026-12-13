#!/usr/bin/env bash
set -e
# Bitta jarayon: FastAPI + bot polling. Railway'da replika sonini 1 qoldiring.
exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}" --log-level info
