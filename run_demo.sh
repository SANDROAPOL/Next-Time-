#!/usr/bin/env bash
# Levanta el servidor con datos de demostración en http://localhost:8000
set -e
cd "$(dirname "$0")"
rm -f timetracker.db timetracker.db-wal timetracker.db-shm
python -m uvicorn server.main:app --port 8000 &
SERVER=$!
sleep 2
python demo/simulate_day.py
echo "Servidor corriendo (PID $SERVER). Ctrl+C para detener."
wait $SERVER
