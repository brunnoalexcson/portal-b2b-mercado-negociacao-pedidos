#!/usr/bin/env bash
set -euo pipefail

PASTA_SERVICO="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
PROJETO="${2:-negociacao-validacao}"
PORTA="${3:-${NEGOCIACAO_HTTP_PORT:-18126}}"
PORTA_CONSOLE="${4:-${NEGOCIACAO_CONSOLE_PORT:-18096}}"

if [ "$PROJETO" != "negociacao-validacao" ]; then
    echo "Use somente a stack descartável negociacao-validacao." >&2
    exit 1
fi

export NEGOCIACAO_HTTP_PORT="$PORTA"
export NEGOCIACAO_CONSOLE_PORT="$PORTA_CONSOLE"

COMPOSE="$(cd "$PASTA_SERVICO" && pwd)/compose.demo.yml"
BASE="http://127.0.0.1:$PORTA"
DEPENDENCIA_PARADA=""

compose() {
    local saida
    if ! saida=$(docker compose -p "$PROJETO" -f "$COMPOSE" "$@" </dev/null 2>&1); then
        echo "Falhou: docker compose $*" >&2
        echo "$saida" >&2
        return 1
    fi
}

religar_dependencia() {
    if [ -n "$DEPENDENCIA_PARADA" ]; then
        compose start "$DEPENDENCIA_PARADA" || true
    fi
}
trap religar_dependencia EXIT

obter_status() {
    local caminho="$1"
    local codigo
    codigo=$(curl -s -o /dev/null -w "%{http_code}" --max-time 5 "$BASE$caminho" 2>/dev/null || true)
    echo "${codigo:-000}"
}

formatar_ms() {
    local ms="$1"
    printf "%d.%02ds" $((ms / 1000)) $(((ms % 1000) / 10))
}

esperar_prontidao() {
    local esperado="$1"
    local limite_s="${2:-45}"
    local inicio_ms agora_ms decorrido_ms limite_ms consecutivas status
    inicio_ms=$(python3 -c 'import time; print(int(time.time()*1000))')
    limite_ms=$((limite_s * 1000))
    consecutivas=0

    while true; do
        status=$(obter_status "/health/ready")
        if [ "$status" = "$esperado" ]; then
            consecutivas=$((consecutivas + 1))
            if [ "$consecutivas" -ge 2 ]; then
                agora_ms=$(python3 -c 'import time; print(int(time.time()*1000))')
                decorrido_ms=$((agora_ms - inicio_ms))
                formatar_ms "$decorrido_ms"
                return 0
            fi
        else
            consecutivas=0
        fi
        agora_ms=$(python3 -c 'import time; print(int(time.time()*1000))')
        decorrido_ms=$((agora_ms - inicio_ms))
        if [ "$decorrido_ms" -ge "$limite_ms" ]; then
            return 1
        fi
        sleep 0.2
    done
}

if ! esperar_prontidao 200 45 >/dev/null; then
    echo "Prontidão inicial não atingiu HTTP 200 em 45s." >&2
    exit 1
fi

for dependencia in broker db; do
    DEPENDENCIA_PARADA="$dependencia"
    compose stop "$dependencia"
    if ! tempo_queda=$(esperar_prontidao 503 10); then
        echo "Prontidão não caiu para HTTP 503 em 10s após parar $dependencia." >&2
        exit 1
    fi
    vivo=$(obter_status "/health")
    if [ "$vivo" != "200" ]; then
        echo "Liveness retornou $vivo com $dependencia parado." >&2
        exit 1
    fi
    codigo_erro=$(curl -s --max-time 5 "$BASE/health/ready" | python3 -c 'import json, sys; print(json.load(sys.stdin).get("codigo"))' 2>/dev/null || true)
    if [ "$codigo_erro" != "DEPENDENCIA_INDISPONIVEL" ]; then
        echo "Prontidão respondeu codigo=$codigo_erro com $dependencia parado." >&2
        exit 1
    fi
    echo "$dependencia indisponivel: health=200; ready=503 codigo=$codigo_erro (tempo=$tempo_queda)"

    compose start "$dependencia"
    DEPENDENCIA_PARADA=""
    # 10 s é o limite do RNF-12 também para a volta; sem reconexão sozinha, o script falha
    if ! tempo_volta=$(esperar_prontidao 200 10); then
        echo "Prontidão não voltou a HTTP 200 em 10s após religar $dependencia." >&2
        exit 1
    fi
    vivo=$(obter_status "/health")
    if [ "$vivo" != "200" ]; then
        echo "Liveness retornou $vivo após religar $dependencia." >&2
        exit 1
    fi
    echo "$dependencia restabelecido: health=200; ready=200 (tempo=$tempo_volta)"
done

TOKEN=$(docker compose -p "$PROJETO" -f "$COMPOSE" exec -T identity python -c "
import json, urllib.request
req = urllib.request.Request('http://127.0.0.1:8000/token?empresa=comprador-validacao&escopo=BUYER', method='POST')
print(json.loads(urllib.request.urlopen(req, timeout=5).read())['access_token'])
")

for replica in app1 app2; do
    (
        compose restart --no-deps "$replica"
        # 60 s: limite para a réplica voltar a healthy
        limite=$((SECONDS + 60))
        until [ "$(docker inspect -f '{{.State.Health.Status}}' "${PROJETO}-${replica}-1")" = "healthy" ]; do
            if [ "$SECONDS" -ge "$limite" ]; then
                echo "$replica não voltou a healthy em 60s." >&2
                exit 1
            fi
            sleep 0.2
        done
    ) &
    pid_reinicio=$!

    total=0
    falhas=0
    while kill -0 "$pid_reinicio" 2>/dev/null; do
        codigo=$(curl -s -o /dev/null -w "%{http_code}" --max-time 3 \
            -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/negociacoes" 2>/dev/null || true)
        total=$((total + 1))
        if [ "${codigo:-000}" != "200" ]; then
            falhas=$((falhas + 1))
        fi
        sleep 0.1
    done
    wait "$pid_reinicio"

    if [ "$total" -eq 0 ] || [ "$falhas" -ne 0 ]; then
        echo "$replica reiniciada com falhas: requisicoes=$total; falhas=$falhas" >&2
        exit 1
    fi
    echo "$replica reiniciada: GET /api/v1/negociacoes=200; requisicoes=$total; falhas=$falhas"
done
