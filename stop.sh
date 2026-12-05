#!/usr/bin/env bash
set -euo pipefail

# Hỗ trợ cả Compose và các container do phiên bản start.sh trước tạo ra.
compose_containers=$(docker ps --quiet --filter 'label=com.docker.compose.project=cinema')
legacy_containers=$(docker ps --quiet --filter 'name=^/cinema-(postgres|api|frontend)$')
if [[ -n "$compose_containers$legacy_containers" ]]; then
    printf '%s\n' "$compose_containers" "$legacy_containers" | xargs docker stop
fi
echo "Đã dừng Cinema Booking System."
