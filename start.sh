#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_ROOT"

legacy_containers=$(docker ps --quiet --filter 'name=^/cinema-(postgres|api|frontend)$')
if [[ -n "$legacy_containers" ]]; then
    echo "Dịch vụ từ bản start.sh cũ đang chạy. Hãy chạy ./stop.sh trước khi khởi động." >&2
    exit 1
fi

docker compose --project-name cinema up --build --detach --wait
echo "Frontend: http://localhost:5173"
echo "API Docs: http://localhost:5173/api/docs"
