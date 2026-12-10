# Validação operacional de Negociação e Leilão — 29/11/2026

**Resultado: aprovado, depois de corrigir um defeito que a própria validação achou.** Suíte completa (196 testes), queda e retorno do Redpanda e do PostgreSQL dentro dos 10 s do RNF-12 e reinício de cada réplica sem falha nas chamadas.

Base: commit `f1ee768` do repositório do grupo mais as mudanças desta validação (`app/adaptadores/kafka.py` e `tests/test_kafka_reconexao.py`), comparado com a [ESP-NEG-001](../../../docs/negociacao/requisitos.md).

## Reexecução em 10/12/2026 (modelo com as tabelas do grupo de Banco)

Base: `main` em `5a5d5e5`, com o teste do CA-55 e a checagem do `codigo` no script, no mesmo projeto `negociacao-validacao`. Saída: [operacao-negociacao-2026-12-10.txt](operacao-negociacao-2026-12-10.txt). As seções seguintes continuam sendo o registro de 29/11.

| Critério | Verificação | Resultado |
|---|---|---|
| CA-61 (RNF-12) | Redpanda parado e religado | `/health` 200 e `/health/ready` 503 com `codigo` `DEPENDENCIA_INDISPONIVEL` em **2,36 s**; volta a 200 em **6,75 s** |
| CA-61 (RNF-12) | PostgreSQL parado e religado | 503 com `DEPENDENCIA_INDISPONIVEL` em **0,23 s**; volta a 200 em **0,86 s** |
| — | Reinício de `app1` e de `app2` | 26 requisições cada, 0 falhas |
| CA-55 (RNF-05) | `test_ca55_cinco_entregas_da_mesma_recusa_fecham_a_direta_uma_vez` em `tests/test_fluxo_real.py`: o mesmo `pedido_atualizado` `RECUSADA` produzido 5 vezes no Redpanda para uma direta com reserva `PENDENTE` | Aprovado: `RECUSADO` em até 10 s, 1 `negociacao_fechada` e 1 linha em `negociacao.processed_events` com o `eventId` |

O script passou a conferir o `codigo` do 503, que o CA-61 exige. Os limites de medição são os da seção 1.

## 1. Evidências obtidas

| Verificação | Resultado | Limite da evidência |
|---|---|---|
| Build e migração em banco vazio (`0001` e `0002`) | Aprovados: a stack só fica saudável depois da migração | Compose de demonstração (`compose.demo.yml`), não o RDS da AWS |
| Suíte automatizada completa | **196 testes aprovados, zero falhas e zero ignorados**, em 34,63 s | 190 de unidade e aceitação em memória e 6 de fluxo real (`tests/test_fluxo_real.py`) contra PostgreSQL, Redpanda e duas réplicas atrás do gateway |
| Queda do Redpanda (RNF-12, CA-61) | `/health` 200 e `/health/ready` 503 em **1,71 s**; retorno a 200 em **6,61 s**, sem reiniciar réplica (limite 10 s nos dois sentidos) | Um broker de demonstração; não testa a perda de um broker num cluster de três |
| Queda do PostgreSQL (RNF-12, CA-61) | `/health` 200 e `/health/ready` 503 em **1,90 s**; retorno a 200 em **0,98 s** | Um banco de demonstração; não testa promoção de réplica |
| Reinício de uma réplica por vez atrás do gateway | `app1`: 27 requisições `GET /api/v1/negociacoes`, 0 falhas; `app2`: 32, 0 falhas | Uma chamada de leitura a cada 0,1 s, sem carga; não mede escrita nem `/health/ready` durante o reinício |
| Retomada dos prazos depois de reiniciar (CA-57, RNF-07) | **Verificada à mão em 26/11** | Não foi reexecutada aqui. A suíte cobre o encerramento com duas réplicas, mas não mede o "até 2 s depois do prazo" |
| CA-56 e CA-58 a CA-60 (concorrência de lances, carga, outbox, isolamento de roles) | Pendentes de roteiro próprio | Fora desta validação. As migrações das roles no kit foram exercitadas no [teste integrado](relatorio-integrado.md) |

Como os tempos foram medidos: o cronômetro começa **depois** que o `docker compose stop` ou `start` retorna. O estado só vale com duas respostas iguais seguidas pelo gateway, o que **não prova** que as duas réplicas mudaram, porque o Nginx faz o rodízio por processo. Numa medição à parte, réplica por réplica, o retorno depois da queda do broker levou de 6 a 7 s em `app1` e em `app2` (quatro quedas, de 5 s e de 30 s).

Artefatos: [JUnit](resultado-negociacao.xml), [saída da verificação operacional](operacao-negociacao.txt) e [script operacional](validar-operacao.sh).

O ambiente foi o projeto Compose descartável `negociacao-validacao`, com PostgreSQL 16, Redpanda, duas réplicas, gateway Nginx na porta 18126 e Redpanda Console na 18096.

## 2. Achados

### Achado 1 — a prontidão não voltava depois da queda do Redpanda (corrigido)

**Antes:** depois que o broker voltava, `/health/ready` continuava em 503 até reiniciar as duas réplicas.

**Causa:** com o broker fora, o `stop()` do consumidor (`aiokafka` 0.15.0) levantava `CancelledError` no lugar do erro original. O `TaskGroup` tratava a saída como cancelamento comum, a publicação da outbox seguia sozinha e o consumidor nunca era recriado.

**Correção em [`app/adaptadores/kafka.py`](../app/adaptadores/kafka.py):**

- o `CancelledError` do `stop()` é tratado, e o cliente do consumidor antigo é fechado;
- um desligamento que chegue durante esse `stop()` continua encerrando o laço (caso específico do Python 3.12);
- a sessão do grupo caiu de 10 s para 6 s, com heartbeat de 2 s. Só com a recriação do consumidor, o retorno levava de 10 a 11 s: o grupo só aceita o consumidor novo depois que o antigo expira.

Testes em [`tests/test_kafka_reconexao.py`](../tests/test_kafka_reconexao.py): recriação do consumidor com o cliente antigo fechado, e desligamento durante o `stop()`. Os dois falhavam no Python 3.12 antes das respectivas correções. O tempo de sessão não tem teste unitário; a evidência é a medição acima.

**Limite:** com 6 s de sessão, um consumidor que fique sem mandar heartbeat por mais que isso sai do grupo. Os handlers rodam fora do laço de eventos, então o heartbeat não depende deles. No kit da turma e na AWS o valor ainda não foi exercitado.

### Achado 2 — reiniciar uma réplica sem `--no-deps` reinicia o gateway

Em [`compose.demo.yml`](../compose.demo.yml), o `gateway` depende de `app1` e `app2` com `restart: true`. Para reiniciar só uma réplica, use `docker compose restart --no-deps app1`.

### Achado 3 — porta do `identity` fixa no Compose da demo

O `gateway` e o `console` aceitam outra porta por variável de ambiente; o `identity` publica sempre a 18107. A stack de validação só sobe com a demo comum parada.

## 3. Como repetir

Na pasta `services/negociacao-service/`, com a demo comum parada. O primeiro comando apaga só a stack de validação; o segundo sobe; o terceiro roda a suíte com JUnit; o quarto faz as quedas e os reinícios:

```bash
docker compose -p negociacao-validacao -f compose.demo.yml down -v
NEGOCIACAO_HTTP_PORT=18126 NEGOCIACAO_CONSOLE_PORT=18096 docker compose -p negociacao-validacao -f compose.demo.yml up -d --build --wait gateway
docker compose -p negociacao-validacao -f compose.demo.yml run --build --rm --no-deps --user "$(id -u):$(id -g)" -v "$(pwd)/validacao:/junit" teste python -m pytest -q -p no:cacheprovider --junitxml=/junit/resultado-negociacao.xml tests
./validacao/validar-operacao.sh "$(pwd)" negociacao-validacao 18126 18096 | tee validacao/operacao-negociacao-$(date +%F).txt
docker compose -p negociacao-validacao -f compose.demo.yml down -v
```

O script para com erro se a prontidão não cair ou não voltar em 10 s, se uma réplica não voltar em 60 s ou se alguma chamada falhar durante o reinício.
