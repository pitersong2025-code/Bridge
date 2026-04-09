#!/usr/bin/env bash
# =============================================================================
# update_agent_auth.sh
#
# Устанавливает SSH-туннель и обновляет токен авторизации Codex в настройках
# агента, запущенного на удалённом сервере.
#
# Использование:
#   bash update_agent_auth.sh
#   bash update_agent_auth.sh --auth-file "C:/Users/siloninyv/.codex/auth.json"
#   bash update_agent_auth.sh --force-refresh
#
# Предварительные требования:
#   • Python 3.7+
#   • SSH-доступ к серверу deploy@155.212.230.131
#   • Файл ~/.codex/auth.json (или путь через --auth-file)
# =============================================================================

set -euo pipefail

# ── Параметры по умолчанию ────────────────────────────────────────────────────
SSH_USER="deploy"
SSH_HOST="155.212.230.131"
REMOTE_PORT=81
LOCAL_PORT=8181
AGENT_URL="http://localhost:${LOCAL_PORT}"
AUTH_FILE=""
FORCE_REFRESH=""
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY_SCRIPT="${SCRIPT_DIR}/check_codex_auth.py"

# ── Разбор аргументов ─────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case "$1" in
        --auth-file)   AUTH_FILE="$2"; shift 2 ;;
        --force-refresh) FORCE_REFRESH="--force-refresh"; shift ;;
        *) echo "Unknown argument: $1"; exit 1 ;;
    esac
done

# ── Проверка наличия Python ───────────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
    echo "[ERROR] python3 not found. Install Python 3.7+ and try again."
    exit 1
fi

# ── Проверка наличия основного скрипта ───────────────────────────────────────
if [[ ! -f "$PY_SCRIPT" ]]; then
    echo "[ERROR] Cannot find check_codex_auth.py at: ${PY_SCRIPT}"
    exit 1
fi

# ── Открытие SSH-туннеля ──────────────────────────────────────────────────────
TUNNEL_PID=""

open_tunnel() {
    echo "[*] Opening SSH tunnel: localhost:${LOCAL_PORT} → ${SSH_HOST}:${REMOTE_PORT}"
    ssh -o StrictHostKeyChecking=no \
        -o ExitOnForwardFailure=yes \
        -o ServerAliveInterval=10 \
        -N -L "${LOCAL_PORT}:localhost:${REMOTE_PORT}" \
        "${SSH_USER}@${SSH_HOST}" &
    TUNNEL_PID=$!
    echo "[*] Tunnel PID: ${TUNNEL_PID}"
    # Wait for the tunnel to become ready
    local attempts=0
    while ! curl -s --max-time 2 "${AGENT_URL}/" &>/dev/null; do
        sleep 1
        attempts=$((attempts + 1))
        if [[ $attempts -ge 15 ]]; then
            echo "[!] Tunnel did not become ready in 15s — proceeding anyway"
            break
        fi
    done
    echo "[OK] Tunnel ready"
}

close_tunnel() {
    if [[ -n "$TUNNEL_PID" ]] && kill -0 "$TUNNEL_PID" 2>/dev/null; then
        echo "[*] Closing SSH tunnel (PID ${TUNNEL_PID})"
        kill "$TUNNEL_PID" 2>/dev/null || true
    fi
}
trap close_tunnel EXIT

# ── Проверка, не открыт ли туннель уже ───────────────────────────────────────
if curl -s --max-time 2 "${AGENT_URL}/" &>/dev/null; then
    echo "[*] Tunnel already active on port ${LOCAL_PORT}"
else
    if command -v ssh &>/dev/null; then
        open_tunnel
    else
        echo "[!] ssh not available — skipping tunnel setup"
        echo "    Start the tunnel manually before running this script:"
        echo "    ssh -L ${LOCAL_PORT}:localhost:${REMOTE_PORT} ${SSH_USER}@${SSH_HOST}"
    fi
fi

# ── Сборка аргументов для Python-скрипта ─────────────────────────────────────
PY_ARGS=(--update-agent --agent-url "$AGENT_URL")

if [[ -n "$AUTH_FILE" ]]; then
    PY_ARGS+=(--auth-file "$AUTH_FILE")
fi

if [[ -n "$FORCE_REFRESH" ]]; then
    PY_ARGS+=("$FORCE_REFRESH")
fi

# ── Запуск проверки и обновления ──────────────────────────────────────────────
echo ""
echo "[*] Running auth check / renewal …"
echo ""
python3 "$PY_SCRIPT" "${PY_ARGS[@]}"
