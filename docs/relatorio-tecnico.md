# Relatório Técnico — Mercado, Negociação/Leilão e Pedidos

**Grupo:** Mercado, Negociação/Leilão e Pedidos  
**Sistema:** Portal B2B Distribuído (disciplina de Sistemas Distribuídos, 2026)  
**Serviços:** `mercado-service` (8105), `negociacao-service` (8106) e `pedidos-service` (8107)  
**Integrantes:** Brunno Alexcson (Mercado), Caio Almeida Oliveira (Negociação/Leilão), Daniel Junio (Pedidos)  
**Especificações:** ESP-MRC-001 v0.23, ESP-NEG-001 v1.15, ESP-PED-001 v2.4  
**Data:** 07/12/2026 (versão final em 14/12/2026)  
**Repositório:** <https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos>

---

## Como ler este relatório

Este relatório trata os três serviços do grupo em um documento só. As seções comuns (contexto, arquitetura, implantação, testes) valem para os três. Onde cada serviço tem regras próprias, há uma subseção por serviço.

Os detalhes completos de cada serviço ficam nos documentos de cada um:

| Serviço | Especificação | Relatório do serviço |
|---|---|---|
| Mercado | [`docs/mercado/requisitos.md`](mercado/requisitos.md) | [`docs/mercado/relatorio-geral.md`](mercado/relatorio-geral.md) |
| Negociação/Leilão | [`docs/negociacao/requisitos.md`](negociacao/requisitos.md) | Validações em `services/negociacao-service/validacao/` |
| Pedidos | [`docs/pedidos/requisitos.md`](pedidos/requisitos.md) | [`docs/pedidos/relatorio-geral.md`](pedidos/relatorio-geral.md) |

Três regras de escrita:

1. **Toda decisão tem situação.** Aceita (vale e está implementada), Confirmada (aceita e confirmada pelo professor ou pelo grupo parceiro) ou Pendente.
2. **Toda decisão aceita aponta onde está.** Arquivo, tabela ou tópico.
3. **O que não foi feito está declarado.** Limitações (seção 14), divergências (seção 15) e pendências (seção 16).

---

## 1. Introdução

### 1.1 Objetivo

O grupo cobre o meio do fluxo do portal: do momento em que oferta e demanda existem até o pedido vendido seguir para a entrega.

- **Mercado** (bloco 5 do diagrama): cruza oferta e demanda por produto. Define a **negociação direta**, quando o comprador escolhe uma oferta, ou forma um **lote de leilão**, quando a demanda supera a oferta.
- **Negociação/Leilão** (bloco 6): conduz a negociação definida pelo Mercado. Na direta, há propostas e contrapropostas; no leilão, lances no lote inteiro. No fim, declara o resultado.
- **Pedidos** (bloco 7): cria o pedido temporário que bloqueia o estoque durante a negociação, efetiva a venda ou cancela, e acompanha o pedido até a entrega.

### 1.2 Escopo entregue

| Serviço | Entregue |
|---|---|
| Mercado | Cópia local de produtos, ofertas e demandas; balanço por produto; vitrine pelo menor preço com ofertas aptas; abertura da direta; sugestão de leilão; formação do lote com janela de adesão; fechamento do lote com preço inicial, incremento e participação; abatimento do saldo no fechamento |
| Negociação/Leilão | Abertura da direta e do leilão a partir dos eventos do Mercado; um pedido temporário por oferta; espera das reservas antes dos lances; lances com incremento mínimo e sigilo; encerramento em `dataFim` com rateio; contrapropostas, aceite, recusa e expiração da direta em 48 h |
| Pedidos | Pedido temporário sem comprador por oferta; acompanhamento da reserva; efetivação ou cancelamento no fechamento; destino informado pelo comprador; frete, troca de transportadora e entrega |
| Os três | Autenticação pelo token do Identity, erros RFC 7807, `X-Correlation-Id`, `Idempotency-Key`, outbox transacional, consumo idempotente, fila de erros (DLT), `/health`, `/health/ready`, `/metrics`, duas réplicas na AWS |

### 1.3 Fora do escopo

- **Fora do portal na v1:** conversão de unidades, compra conjunta, lance em parte do lote, nota fiscal, pagamento, estorno, notificação ativa (e-mail, push, WebSocket).
- **De outros grupos:**
  - cadastrar produtos e ofertas, e reservar, liberar e baixar estoque: Fornecimento e Produtos;
  - cadastrar demandas: Compra e Demanda;
  - cotar frete e entregar: Logística e Transporte;
  - login e empresas: Autenticação;
  - modelo do banco: Banco de Dados;
  - ambiente AWS: Infraestrutura.

### 1.4 Uso de inteligência artificial

No **Mercado**, o responsável (Brunno Alexcson) usou o modelo **Claude Opus 5.5**, da Anthropic, na especificação (ESP-MRC-001), no código e nos testes do `mercado-service` e na revisão e análise das issues. As decisões de negócio, a revisão do que a IA produziu e os commits ficaram com o responsável. O detalhe está no [relatório geral do Mercado](mercado/relatorio-geral.md), seção 1.4.

Na **Negociação/Leilão**, o responsável (Caio Almeida Oliveira) usou o modelo **Claude Opus 5.5**, da Anthropic, pelo Claude Code, na especificação (ESP-NEG-001), no código e nos testes do `negociacao-service`, nos roteiros de validação (`validacao/`) e na análise das issues e das migrações do grupo de Banco. Em algumas rodadas de validação no Docker, tarefas foram repassadas a um modelo **Gemini**, do Google, pela CLI `agy`. As decisões de negócio (registradas na ESP), a revisão do que a IA produziu e os commits ficaram com o responsável; o que foi gerado passou pela suíte automatizada (seção 11.1) e pela avaliação do grupo de Teste e Qualidade (seção 11.2).

Em **Pedidos**, o responsável (Daniel Junio) usou o modelo **Claude Opus 5.5**, da Anthropic, pelo Claude Code, na especificação (ESP-PED-001), no código e nos testes do `pedidos-service`, nos roteiros de validação (`services/pedidos-service/validacao/`), nos testes manuais na AWS e na análise das issues. As decisões de negócio (registradas no §13 da ESP), a revisão do que a IA produziu e os commits ficaram com o responsável; o que foi gerado passou pela suíte automatizada (seção 11.1) e pela avaliação do grupo de Teste e Qualidade (seção 11.2).

---

## 2. Contexto

### 2.1 Fluxo de ponta a ponta

| # | Quem age | Evento ou ação | Efeito no grupo |
|---|---|---|---|
| 1 | Produtos, Fornecimento, Demanda | `produto_*`, `fornecimento_*`, `estoque_atualizado`, `demanda_*` | Mercado atualiza as cópias locais e o balanço |
| 2 | Comprador (portal) | `POST /api/v1/mercado/negociacoes` | Mercado valida e publica `modo_negociacao_definido` (`VENDA_DIRETA`) |
| 2' | Fornecedores (portal) | Aceites na sugestão de leilão | No fechamento do lote (T1), Mercado publica `modo_negociacao_definido` (`LEILAO_DIRETO`) e `leilao_iniciado` |
| 3 | Negociação | Consome o evento do Mercado | Abre a negociação com o mesmo `negociacaoId` e publica um `pedido_temporario_solicitado` por oferta |
| 4 | Pedidos → Fornecimento | `pedido_criado` → reserva de estoque | Pedidos publica `pedido_atualizado` com a reserva confirmada ou recusada |
| 5 | Negociação | Consome `pedido_atualizado` | No leilão, só libera os lances quando nenhuma reserva está pendente; oferta recusada sai do lote |
| 6 | Compradores e fornecedores | Lances ou propostas (API da Negociação) | Negociação publica `lance_realizado` |
| 7 | Negociação | Fim do leilão (T2) ou acordo, recusa ou expiração da direta | Publica `negociacao_fechada` |
| 8 | Pedidos e Mercado | Consomem `negociacao_fechada` | Pedidos efetiva a venda ou cancela; Mercado abate o saldo da demanda |
| 9 | Comprador → Pedidos → Logística | Destino informado; `pedido_atualizado` em `AGUARDANDO_FRETE` | Logística cota e entrega; Pedidos chega a `ENTREGUE` |

O mesmo `negociacaoId`, criado pelo Mercado, identifica a negociação nos três serviços e é a chave de partição dos eventos dela.

### 2.2 Regras do professor que mais pesaram

| Regra | Onde entra |
|---|---|
| Oferta ≥ demanda: direta; demanda > oferta: sugerir leilão ao fornecedor | Mercado (balanço e sugestão) |
| Ofertas de vários fornecedores no mesmo leilão, valor dividido proporcionalmente, lance inicial pela soma ponderada | Mercado (lote e participação) e Negociação (rateio) |
| Lance no lote inteiro; quem quer parte usa a direta | Negociação |
| Estoque bloqueado por pedido temporário sem comprador ao criar a negociação | Negociação pede, Pedidos cria, Fornecimento reserva |
| "Leilão reverso" é só mostrar o menor preço | Mercado (vitrine), sem evento próprio |
| Duração do leilão padrão ou escolhida pelo fornecedor | Mercado (24 h por padrão) e Negociação (encerra em `dataFim`) |

---

## 3. Arquitetura

### 3.1 Visão geral

```text
 Produtos / Fornecimento / Demanda ──eventos──► MERCADO ──modo_negociacao_definido, leilao_iniciado──► NEGOCIAÇÃO
                                                   ▲                                                      │
                                                   └──────────────── negociacao_fechada ◄─────────────────┤
                                                                                                          │
                                      pedido_temporario_solicitado, negociacao_fechada ◄──────────────────┘
                                                                                                          ▼
 Fornecimento ◄── pedido_criado / pedido_atualizado ──► PEDIDOS ◄── frete_*, entrega_concluida ── Logística
                                                          │
                                                  pedido_atualizado ──► Negociação (reservas), Logística

 Portal ──HTTPS──► ALB ──► gateway (Nginx) ──► /api/v1/mercado | /api/v1/negociacoes | /api/v1/pedidos  (JWT do Identity)
 Banco: PostgreSQL 17 (RDS), modelo do grupo de Banco (BDSD) │ Kafka: Redpanda com SASL_SSL │ duas réplicas (app1, app2)
```

### 3.2 Responsabilidades

| Serviço | Faz | Não faz |
|---|---|---|
| Mercado | Decide o modo, forma o lote, calcula preço inicial, incremento e participação | Conduz propostas e lances; grava no `public` |
| Negociação | Conduz propostas, lances e encerramento; rateia o valor vencedor; grava a negociação e as ofertas dela no `public` | Compara oferta × demanda; forma o lote; mantém cópia das ofertas |
| Pedidos | Bloqueia o estoque com o pedido temporário, vende ou cancela, acompanha a entrega | Reserva estoque (Fornecimento); escolhe transportadora (Logística) |

Nenhum serviço chama outro por HTTP nos fluxos de negócio. A única chamada síncrona é a busca das chaves públicas (JWKS) no Identity, com cache.

### 3.3 Stack (igual nos três)

| Camada | Escolha |
|---|---|
| Linguagem e API | Python 3.12, FastAPI, Uvicorn |
| Banco | PostgreSQL 17 com psycopg 3 |
| Mensageria | Kafka/Redpanda com aiokafka; `SASL_SSL` (SCRAM-SHA-256) na AWS |
| Autenticação | PyJWT, RS256, JWKS do Identity |
| Observabilidade | OpenTelemetry, Prometheus, logs com `correlationId` |
| Contêiner | Imagem `python:3.12-slim`, usuário não root, varredura do Trivy no CI |
| Testes | pytest; PostgreSQL e Redpanda reais no compose de demonstração |

### 3.4 Organização do repositório

| Pasta | Conteúdo |
|---|---|
| `services/mercado-service`, `services/negociacao-service`, `services/pedidos-service` | Código, testes, Dockerfile e compose de cada serviço |
| `docs/mercado`, `docs/negociacao`, `docs/pedidos` | Especificação (modelo ERS-LLM), contratos dos eventos (JSON Schema e exemplos) e relatórios |
| `.github/workflows/deploy-*.yml` | Um pipeline de deploy por serviço |

Os três serviços seguem o mesmo desenho interno, com portas e adaptadores:

- `app/dominio.py` tem as regras puras, sem banco, Kafka nem HTTP;
- `app/portas.py` tem os contratos;
- `app/adaptadores/` tem PostgreSQL, Kafka, JWKS e telemetria;
- `app/http.py` tem as rotas.

---

## 4. Modelo de domínio

### 4.1 Mercado

| Entidade | Estados |
|---|---|
| Demanda | `AGUARDANDO` → `ATENDIDA` (saldo zerado) ou `CANCELADA` |
| Sugestão de leilão | `ABERTA` → `EM_FORMACAO` (primeiro aceite) → `CONVERTIDA` (lote fechado) ou `ENCERRADA` (gatilho falso) |
| Negociação (formação original) | `ABERTA` → `CONCLUIDA` ou `SEM_ACORDO` |

Regras centrais:
- **Gatilho da sugestão:** demanda > oferta × (1 + excesso mínimo), com padrão de 0%.
- **Janela de adesão:** 60 min a partir do primeiro aceite.
- **Fechamento antecipado do lote:** quando todos os fornecedores elegíveis entraram ou quando o gatilho fica falso.
- **Preço inicial:** Σ quantidade × preço.
- **Incremento mínimo:** max(0,01; 1% do preço inicial).
- **Participação:** com 4 casas, pelo maior resto, para a soma dar exatamente 1,0000.

### 4.2 Negociação/Leilão

| Modo | Estados |
|---|---|
| Leilão (`LEILAO_DIRETO`) | `AGUARDANDO_RESERVAS` → `ABERTA` (lances) → `ENCERRADO` (com vencedor) ou `DESERTO` |
| Direta (`VENDA_DIRETA`) | `ABERTA` (propostas) → `ENCERRADO` (aceite ou compra imediata), `RECUSADO` ou `EXPIRADO` (48 h) |

Regras centrais:
- **Lance:** precisa ser ≥ melhor lance + incremento mínimo. O nome dos concorrentes fica em sigilo, e quem tem oferta no lote não dá lance nele.
- **Rateio do valor vencedor:** pela proporção exata do valor de cada oferta.
- **Proposta da direta:** não passa do preço da oferta.
- **Reserva recusada:** retira a oferta do lote, e o preço inicial, o incremento e a participação são recalculados pelas mesmas regras do Mercado.

### 4.3 Pedidos

Status: `CRIADO` (pedido temporário, sem comprador; a reserva confirmada não muda o status) → `VENDA_CONCLUIDA` → `AGUARDANDO_FRETE` (destino informado) → `FRETE_SELECIONADO` → `ENTREGUE`, ou `CANCELADO` (reserva recusada ou fechamento sem o pedido).

Regras centrais:
- Um pedido por negociação e oferta.
- O fechamento só é aplicado se estiver inteiro e coerente com os pedidos da negociação.
- O destino é informado pelo comprador depois da venda.
- Na troca de transportadora ou no frete indisponível, o pedido não é cancelado.

### 4.4 Formatos comuns

| Dado | Formato |
|---|---|
| IDs | UUID minúsculo |
| Quantidade | Inteira (colunas `INT` do modelo do banco) |
| Dinheiro | 2 casas na API e nos eventos; `Decimal` nas contas |
| Instantes | ISO 8601 em UTC |
| Envelope dos eventos | O do kit: `eventId`, `eventType`, `eventVersion`, `timestamp`, `source`, `correlationId`, `aggregateId`, `payload` |

---

## 5. API REST

| Serviço | Rotas principais | Perfil |
|---|---|---|
| Mercado (`/api/v1/mercado`) | `GET /produtos/{id}/balanco`, `GET /produtos/{id}/ofertas`, `GET /demandas/{id}`, `POST /negociacoes`, `GET /negociacoes[/{id}]`, `GET /sugestoes-leilao`, `POST/PUT/DELETE /sugestoes-leilao/{id}/aceites[...]` | Comprador e fornecedor, conforme a rota |
| Negociação (`/api/v1/negociacoes`) | `GET /`, `GET /{id}`, `GET`/`POST /{id}/lances`, `GET`/`POST /{id}/propostas`, `POST /{id}/aceitar`, `POST /{id}/recusar` | Lance: comprador; direta: participantes |
| Pedidos (`/api/v1/pedidos`) | `GET /`, `GET /{id}`, `GET /{id}/historico`, `PUT /{id}/destino` | Consulta: comprador, fornecedor, administrador da empresa e suporte; destino: só o comprador |
| Os três | `GET /health`, `GET /health/ready`, `GET /metrics` | Público |

Nenhum serviço cria negociação nem pedido por HTTP fora do fluxo: o leilão e a direta nascem dos eventos do Mercado, e o pedido nasce do evento da Negociação.

**Padrões comuns:**
- erros em `application/problem+json` (RFC 7807), com `codigo` e `correlationId`;
- ordem de verificação: token → contexto → perfil → validação → recurso → idempotência → regra de negócio;
- `Idempotency-Key` nos `POST`;
- `X-Correlation-Id` em toda resposta.

---

## 6. Integração por eventos

| Tópico | Produtor | Consumidores | Chave |
|---|---|---|---|
| `modo_negociacao_definido` | Mercado | Negociação | `negociacaoId` |
| `leilao_iniciado` | Mercado | Negociação | `negociacaoId` |
| `pedido_temporario_solicitado` | Negociação | Pedidos | `negociacaoId` |
| `pedido_criado` | Pedidos | Fornecimento (reserva) | `pedidoId` |
| `pedido_atualizado` | Pedidos | Negociação (reserva), Fornecimento (liberação e baixa), Logística (frete) | `pedidoId` |
| `lance_realizado` | Negociação | Portal e auditoria | `negociacaoId` |
| `negociacao_fechada` | Negociação | Pedidos (venda ou cancelamento), Mercado (saldo da demanda) | `negociacaoId` |
| `mercado.dlt`, `negociacao.dlt`, `pedidos.dlt` | Cada serviço | Operação e QA | Chave original |

**Eventos de fora do grupo:**
- **Mercado:** consome `produto_*`, `fornecimento_*`, `estoque_atualizado` e `demanda_*`.
- **Pedidos:** consome os eventos de produto, oferta e reserva do Fornecimento, e os de frete e entrega da Logística.
- **Negociação:** não mantém cópia de ofertas. Tudo vem nos eventos do Mercado.

**Garantias, iguais nos três:**
- **Outbox transacional:** o evento é gravado na mesma transação da mudança, e o publicador envia com `acks=all`.
- **Consumo idempotente:** o `eventId` é registrado em `processed_events` na mesma transação do efeito.
- **Retentativas e DLT:**
  - mensagem inválida vai direto para a DLT;
  - erro inesperado: até 3 execuções, com esperas de 1 s e 2 s, e depois a DLT;
  - banco fora do ar: o offset não é confirmado e a mensagem é reentregue.

Os schemas e exemplos de cada tópico ficam em `docs/<serviço>/contratos/`. Os testes de contrato conferem que os exemplos de um serviço passam nos schemas dos outros.

---

## 7. Segurança

| Item | Como funciona nos três |
|---|---|
| Autenticação | JWT RS256 do Identity, com `kid`; `iss = identity-service`, `aud = b2b-platform`; chave do JWKS com cache |
| Contexto | `view_mode = SINGLE`, `tenant_id` (a empresa) e `active_scope` obrigatórios |
| Autorização | Por perfil (`active_scope`) em cada rota. Mercado e Negociação: `BUYER` ou `SUPPLIER`. Pedidos também aceita o administrador da empresa e o suporte nas consultas |
| Sigilo entre empresas | A demanda só aparece ao dono (Mercado); os nomes dos concorrentes no leilão não aparecem (Mercado e Negociação); o pedido só aparece ao comprador e ao fornecedor dele (Pedidos) |
| Conflito de interesse | Oferta da própria empresa não é negociada (Mercado); fornecedor do lote não dá lance nele (Negociação) |
| Banco | Uma role por serviço (`svc_mercado`, `svc_negociacao`, `svc_pedidos`), só com DML; nenhum serviço cria tabelas na AWS |
| Kafka e imagem | `SASL_SSL` com o certificado da Infra; usuário não root; Trivy antes do deploy |

---

## 8. Persistência e consistência

O modelo do banco é do grupo de Banco de Dados (`zzMaverick/BDSD`). No RDS, só as migrations dele mudam tabelas.

| Serviço | Onde grava | Migrations do BDSD |
|---|---|---|
| Mercado | Schema `mercado`: cópias de produto, oferta e demanda, sugestão, aceites, negociações (formação original), outbox, eventos processados e idempotência. **Não grava no `public`** | `011_mercado_provisorio` (igual ao Alembic 0003 do serviço) |
| Negociação | `public.processo_negociacao`, `public.negociacao_detalhe`, `public.negociacao_lance`, `public.negociacao_proposta` e uma linha de `public.fornecimento` por oferta da negociação, ligada à oferta do Fornecimento em `fornecimentos.fornecimento_oferta`; schema `negociacao` para a situação da reserva, o id da oferta no Mercado e as tabelas técnicas | `006_negociacao`, `008_fornecimentos` (vínculo), `014_schema_negociacao` (provisória) |
| Pedidos | `pedidos.pedido_temporario` antes da venda; `public.pedido` depois; histórico e auditoria em `pedidos.*`; destino em `public.endereco` | `005_pedidos`, `009_pedido_temporario`, `012_produto_detalhe` |

**Consistência:**
- **Dentro de cada serviço:** cada mensagem ou requisição é uma transação. Estado, outbox e evento processado entram juntos.
- **Entre serviços:** consistência eventual, sem transação distribuída. A reserva de estoque é uma saga coreografada:
  1. a Negociação pede o pedido temporário;
  2. o Pedidos cria o pedido e o Fornecimento reserva o estoque;
  3. o `pedido_atualizado` devolve o resultado à Negociação.
- **Concorrência entre as duas réplicas:**
  - Mercado: trava por produto (`SELECT … FOR UPDATE` em `mercado.produto_lock`);
  - Negociação: trava da linha da negociação (`SELECT … FOR UPDATE` em `public.processo_negociacao`);
  - Pedidos: trava por negociação (`pg_advisory_xact_lock`) e unicidade por negociação e oferta;
  - nos três: a outbox usa `FOR UPDATE SKIP LOCKED`, e os agendadores de prazo são idempotentes.

---

## 9. Tratamento de falhas

| Falha | Comportamento nos três |
|---|---|
| Banco fora do ar | API responde 503 `DEPENDENCIA_INDISPONIVEL`; o consumidor não confirma o offset; `/health/ready` dá 503 |
| Kafka fora do ar | Os eventos esperam na outbox; `/health/ready` dá 503 |
| Evento inválido | Vai para a DLT do serviço com o motivo |
| Evento repetido | Descartado por `processed_events` |
| Réplica cai no meio da publicação | A outra réplica publica da outbox com o mesmo `eventId` |
| Reserva recusada | Negociação tira a oferta do lote (o leilão termina `DESERTO` se não sobrar nenhuma); Pedidos cancela o pedido |
| Fechamento repetido ou incoerente | Mercado ignora a repetição; Pedidos manda o fechamento incompatível para a `pedidos.dlt` (`FECHAMENTO_INCOMPATIVEL`), sem efeito parcial |

---

## 10. Implantação

Cada serviço tem um pipeline em `.github/workflows/`, no modelo da Infraestrutura:

1. roda a suíte de testes (e o fluxo real com PostgreSQL e Redpanda) antes do build;
2. constrói a imagem e a varre com o Trivy;
3. publica no ECR;
4. atualiza pelo SSM uma instância de cada vez (`app1` e depois `app2`).

A configuração vem do `.env` gerado pela Infra a partir do Secrets Manager:
- `DATABASE_URL` com a role do serviço;
- as variáveis do Kafka seguro;
- `JWKS_URL`, `JWT_ISSUER` e `JWT_AUDIENCE`.

Nenhum serviço roda migração na AWS.

**Execução local:** cada serviço tem um `compose.<serviço>.yml` e um `compose.demo.yml`, com gateway, duas réplicas e Redpanda. Isso permite demonstrar os fluxos sem depender dos outros grupos, como pede a regra de demonstração do professor.

---

## 11. Testes e validação

### 11.1 Testes automatizados

| Serviço | Testes (com os parametrizados) | Resultado |
|---|---|---|
| Mercado | 271 | Em 14/12: 267 aprovados com PostgreSQL; 4 só rodam no compose de demonstração, onde também passam |
| Negociação | 234, mais 46 testes Node do cliente de UX | Em 10/12: 218 aprovados sem banco e 16 de fluxo real no compose de demonstração, também na CI do deploy |
| Pedidos | 129, mais 46 testes Node do cliente de UX | Todos aprovados no deploy (relatório de Pedidos, seção 13) |

**O que os testes cobrem:**
- **Nos três:**
  - os critérios de aceitação de cada especificação, rodando em memória pelas portas;
  - os contratos de eventos, conferidos contra os schemas dos parceiros;
  - o Kafka seguro;
  - um fluxo real com Redpanda, duas réplicas e gateway.
- **Teste integrado dos três serviços:** foi feito em 28 e 29/11 e está registrado em `services/negociacao-service/validacao/relatorio-integrado.md`.
- **Validação operacional da Negociação:** feita em 29/11 e repetida em 10/12 no modelo do grupo de Banco, e registrada em `services/negociacao-service/validacao/relatorio-operacional.md`. Em 10/12, com o Redpanda parado, o `/health/ready` passou a 503 em 2,36 s e voltou a 200 em 6,75 s depois de religado; com o PostgreSQL, em 0,23 s e 0,86 s, dentro dos 10 s do RNF-12. O reinício de cada réplica atrás do gateway não teve falha nas chamadas, e o CA-55 (a mesma recusa entregue 5 vezes fecha a venda direta uma vez só) passou.

### 11.2 Avaliação do grupo de Teste e Qualidade

| Serviço | Parecer | Conformidade | Observação |
|---|---|---|---|
| Mercado | Aprovado com ressalvas | 59 de 59 (100%) | Defeito E-01 (exemplos do Pedidos) e risco R-01 (deploy sem testes) corrigidos |
| Negociação | Validação parcial | 56 de 63 (88,9%) | Relatório final de 07/12. NEG-CA-60 falhou (permissões no `public`; critério reescrito e demonstração corrigida na #57; o QA não consegue retestar de fora, porque exige acesso ao banco com o `svc_negociacao`). NEG-CA-57 e NEG-CA-58 não executados (#46). NEG-CA-55, 56, 59 e 61 não comprovados: atendidos na rodada de 03/12 (61 de 63), não foram repetidos depois da troca para as tabelas do grupo de Banco |
| Pedidos | Aprovado | 39 de 39 (100%) | E-01 corrigido em `e20c75b` |

Mercado e Pedidos ficam acima da meta de 85%. A Negociação, isolada, não comprova a meta (limite inferior de 80,1% no relatório do QA); os três serviços juntos, sim (154 de 161, 95,7%). Os relatórios estão no repositório do QA (`AmandaBfa/AED---Processo-e-Artefato-SD-`, `docs/portal-b2b-mercado-negociacao-pedidos/`).

No relatório final do QA, de 14/12 (`docs/relatorio-final-qa-2026-12-14.md`), feito só na AWS, o grupo está **aprovado**: 79 verificações de robustez, 20 de segurança, 7 de visão por persona e de concorrência, um leilão completo e 600 leituras sem erro 5xx (§11.3). Essa rodada não mediu de novo a conformidade por critério; os números da tabela continuam os de 07/12.

### 11.3 Ambiente da AWS (07/12, 10/12, 13/12 e 14/12/2026)

| Teste | Resultado |
|---|---|
| `GET /health/ready?full=true` no ALB | `READY`: os três serviços `HTTP 200`, banco UP, Redpanda 3/3 brokers |
| `GET /api/v1/mercado/negociacoes` sem token | 401 `TOKEN_INVALIDO` em RFC 7807, com `X-Service-Name: mercado-service` |
| Fluxo completo autenticado (10/12, pela API) | Venda direta: compra imediata (201) até o pedido em `VENDA_CONCLUIDA` e depois `AGUARDANDO_FRETE`, com o frete aberto na Logística. Leilão: sugestão aberta por demanda acima da oferta, aceite do fornecedor, `LEILAO_DIRETO`, reserva confirmada, lance do comprador e encerramento pela Negociação, com o Mercado em `CONCLUIDA` e o pedido em `VENDA_CONCLUIDA`. IDs no relatório geral do Mercado, seção 13.3 |
| API de Pedidos por perfil (13/12) | 153 de 153 verificações com 4 personas, 7 contextos e 5 pedidos reais: o comprador vê só o que comprou, o fornecedor vê também o pedido temporário cancelado sem comprador, a transportadora recebe 403 e outra empresa recebe 404; destino com 422, 403, 404, 200 sem versão nova e 409 conforme a ESP. Detalhe em `services/pedidos-service/validacao/testes-manuais-aws-2026-12-13/`. Em 14/12, o QA confirmou o isolamento: pedido e histórico de outra empresa dão 404 com a mesma resposta de um id inexistente, e destino com campos a mais (`status`, `valorTotal`) dá 422 sem mudar o pedido |
| Fluxo completo pelo portal (13/12) | Comprador da Filial: demanda, vitrine, venda direta com compra imediata, pedido em `VENDA_CONCLUIDA` em 1,5 s, destino pela tela de Pedidos, solicitação de frete aberta pela Logística em 0,45 s, cotação da transportadora e frete escolhido pela tela, com o pedido em `FRETE_SELECIONADO` e a entrega criada em `AGUARDANDO_COLETA`. Só a entrega não foi conferida |
| Mercado pelo portal (14/12) | Produto novo em KG e oferta da Matriz de 80 kg. Venda direta de 20 kg com compra imediata (R$ 760,00, venda fechada e pedido criado). Demanda de 120 kg: balanço `DEMANDA_EXCEDENTE` (60 × 120) e sugestão aberta; aceite de 60 kg com `duracaoLeilaoMinutos = 3`, que fechou o lote (único fornecedor elegível); dois lances da Filial; leilão encerrado pela Negociação no horário, `CONCLUIDA` no Mercado, pedido de R$ 2.400,00 e saldo da demanda de 120 para 60. Depois da correção das telas (UI-UX#35), o aceite em minutos também foi feito pela tela, com leilão de 3 min criado. IDs no relatório geral do Mercado, seção 13.3 |
| Leilão e concorrência pelo QA (14/12) | Leilão `9cc25d29` com `duracaoLeilaoMinutos = 3`: encerrado pela Negociação 186 s depois, com o pedido em `VENDA_CONCLUIDA`, a oferta confirmada com 100% do lote, o estoque de 15 para 13 t e a reserva de volta a 0. Lance abaixo do preço inicial, negativo, em texto ou com campo a mais: 422; fornecedor dando lance: 403; lance igual ao melhor: 422; lance depois do fim: 409. Oito lances iguais ao mesmo tempo: 1 aceito e 7 com 422, sem 5xx; dois aceites ao mesmo tempo da mesma sugestão: 1 leilão só; o fechamento gerou 1 pedido. Carga leve de 600 leituras (10 em paralelo): nenhum 5xx, p95 de 178 ms em `/negociacoes` e de 553 ms em `/pedidos`. Status report do QA de 14/12 |

Desde a noite de 10/12, a API só responde pelo domínio oficial `https://portal-b2b.printf-pedro.com.br` (o ALB direto devolve 403), e o `/health/ready` público não mostra mais o detalhe de cada serviço. No relatório diário do QA de 10/12, o grupo passou nas 27 verificações feitas na AWS.

---

## 12. Registro de decisões (ADRs)

As decisões de cada serviço estão nas especificações:
- **Mercado:** DG-01 a DG-72 na ESP-MRC-001, resumidas em ADRs no relatório do Mercado;
- **Negociação:** D1 a D61 na ESP-NEG-001, com as principais resumidas no fim desta seção;
- **Pedidos:** ADR-001 a ADR-026 no relatório de Pedidos.

Aqui ficam as decisões que envolvem o grupo inteiro.

### Índice

| ADR | Decisão | Situação |
|---|---|---|
| GRP-001 | Três serviços com fronteira pelo diagrama do professor | Confirmada pelo grupo |
| GRP-002 | Integração só por eventos, com o `negociacaoId` do Mercado nos três | Confirmada pelo grupo |
| GRP-003 | Reserva do estoque antes dos lances, por saga coreografada | Confirmada pelo grupo |
| GRP-004 | Preço inicial, incremento e participação calculados pelo Mercado e recalculados pela Negociação com as mesmas regras | Confirmada pelo grupo |
| GRP-005 | Mesmo padrão técnico nos três serviços | Aceita |
| GRP-006 | Banco do grupo de Banco, sem migrações nossas na AWS | Confirmada pelo grupo de Banco |
| GRP-007 | Quem grava a negociação e as ofertas dela no `public` é a Negociação | Aceita (07/12) |

### GRP-001: Três serviços com fronteira pelo diagrama

- **Contexto:** o diagrama do professor separa Mercado (5), Negociação/Leilão (6) e Pedidos (7), e o grupo tem três integrantes.
- **Decisão:** um serviço por bloco, com um responsável por serviço. O Mercado decide o modo e forma o lote, a Negociação conduz, e o Pedidos bloqueia o estoque e vende.
- **Alternativas:** um serviço só para o grupo; juntar Negociação e Pedidos.
- **Consequências:** cada serviço escala e é implantado sozinho. As fronteiras exigem contratos de eventos bem fechados entre os três.
- **Evidência:** `services/*-service`; especificações em `docs/*/requisitos.md`.
- **Situação:** Confirmada pelo grupo.

### GRP-002: Integração só por eventos, com o `negociacaoId` do Mercado

- **Contexto:** o kit proíbe chamadas síncronas entre serviços nos fluxos, e a mesma negociação precisa ser reconhecida nos três.
- **Decisão:** o Mercado gera o `negociacaoId`, e ele é a chave de todos os eventos da negociação (`modo_negociacao_definido`, `leilao_iniciado`, `pedido_temporario_solicitado`, `lance_realizado`, `negociacao_fechada`).
- **Alternativas:** a Negociação gerar o id; chamadas HTTP entre os serviços.
- **Consequências:** ordem garantida dentro de cada tópico e rastreio de ponta a ponta. Nenhum serviço fica parado se outro cair.
- **Evidência:** schemas em `docs/*/contratos/`; testes de contrato.
- **Situação:** Confirmada pelo grupo (19/11).

### GRP-003: Reserva do estoque antes dos lances

- **Contexto:** o professor manda bloquear o estoque com um pedido temporário ao criar a negociação.
- **Decisão:**
  - a Negociação pede um pedido temporário por oferta (`pedido_temporario_solicitado`);
  - o Pedidos cria o pedido e o Fornecimento reserva o estoque;
  - o leilão só abre os lances quando nenhuma reserva está pendente;
  - oferta recusada sai do lote.
- **Alternativas:** o Mercado pedir as reservas; reservar já no aceite do lote.
- **Consequências:** nenhum lance em estoque que não existe. O lote vigente pode ficar diferente da formação original do Mercado.
- **Evidência:** D35 da ESP-NEG-001; RF-02 e RF-03 da ESP-PED-001; DG-51 da ESP-MRC-001.
- **Situação:** Confirmada pelo grupo.

### GRP-004: Mesmas regras de cálculo do lote nos dois serviços

- **Contexto:** o Mercado calcula o lote em T1, e a Negociação precisa recalcular quando uma reserva é recusada.
- **Decisão:** preço inicial = Σ quantidade × preço; incremento = max(0,01; percentual × preço inicial); participação com 4 casas pelo maior resto. A Negociação usa o percentual enviado pelo Mercado. O rateio do valor vencedor usa a proporção exata do valor.
- **Alternativas:** a Negociação pedir novo cálculo ao Mercado.
- **Consequências:** valores iguais nos dois serviços, sem nova ida ao Mercado.
- **Evidência:** `participacoes` e `incremento_minimo` em `mercado-service/app/dominio.py`; D36, D47 e D48 da ESP-NEG-001; issue #11.
- **Situação:** Confirmada pelo grupo (25/11).

### GRP-005: Mesmo padrão técnico nos três

- **Contexto:** os três serviços têm as mesmas exigências do kit: idempotência, DLT, observabilidade e duas réplicas.
- **Decisão:**
  - mesma stack, com portas e adaptadores;
  - outbox transacional, consumo idempotente, 3 execuções antes da DLT;
  - RFC 7807, `Idempotency-Key` e `X-Correlation-Id`;
  - especificação no modelo ERS-LLM do QA.
- **Alternativas:** cada integrante escolher a própria stack.
- **Consequências:** os três podem ser revisados e mantidos por qualquer integrante, e o QA avalia os três com o mesmo método.
- **Evidência:** `app/adaptadores/` dos três serviços; D44 da ESP-NEG-001.
- **Situação:** Aceita.

### GRP-006: Banco do grupo de Banco, sem migrações nossas na AWS

- **Contexto:** depois do reset da AWS, as roles dos serviços não podem criar tabelas no RDS. O modelo único é mantido pelo grupo de Banco.
- **Decisão:** no RDS, as tabelas dos três vêm das migrations do BDSD: 005, 006, 009, 011, 012 e 014. Pedidos e Negociação removeram as próprias migrações. O Mercado mantém o Alembic só para o ambiente local; na AWS, quem cria o schema dele é a 011, idêntica ao Alembic.
- **Alternativas:** cada serviço criar o próprio schema na subida.
- **Consequências:** os três saíram do 503 na AWS. Mudanças no banco passam pelo grupo de Banco.
- **Evidência:** migrations do BDSD; `/health/ready` dos três com `HTTP 200` em 07/12.
- **Situação:** Confirmada pelo grupo de Banco.

### GRP-007: A Negociação grava a negociação e as ofertas dela no `public`

- **Contexto:** no modelo do BDSD, `public.fornecimento` é a oferta dentro de uma negociação e depende de `public.processo_negociacao`. O preço e a quantidade dessas linhas mudam durante a negociação.
- **Decisão:** a Negociação grava as duas tabelas a partir do evento do Mercado (D55 e D59 da ESP-NEG-001). O Mercado não grava no `public`, e os eventos não mudam.
- **Alternativas:** o Mercado gravar as linhas antes de publicar.
- **Consequências:** quem muda os dados é quem conduz a negociação. O Pedidos encontra a oferta da negociação no `public` quando o pedido chega.
- **Evidência:** `negociacao-service/app/adaptadores/postgres.py`; commits `1e85310` e `a1b59d3`.
- **Situação:** Aceita (07/12).

### Principais decisões da Negociação/Leilão

As decisões D1 a D61 estão na seção 13 da ESP-NEG-001 ([`docs/negociacao/requisitos.md`](negociacao/requisitos.md)), cada uma com data, autor e motivo; as substituídas continuam lá, marcadas como tal. A tabela resume as que mais definem o serviço. As que envolvem os outros serviços estão nas GRP acima: D35 na GRP-003; D36, D47 e D48 na GRP-004; D44 na GRP-005; D55 e D59 na GRP-007. Todas estão aceitas e implementadas.

| Decisão | O que ficou |
|---|---|
| D5 | Dois modos na v1, o leilão (`LEILAO_DIRETO`) e a venda direta (`VENDA_DIRETA`), sem leilão reverso (regra P11 do professor) |
| D8 | Encerramento automático no prazo, por um agendador idempotente que funciona com duas réplicas e também fecha o que venceu com o serviço parado; sem rota de encerramento manual |
| D9 | Dinheiro com até 2 casas na API, `Decimal` no código e `NUMERIC(18,4)` no banco, para seguir o `DECIMAL(18,4)` do modelo do grupo de Banco e não perder centavos no rateio. Era a ADR 0001 |
| D14 | Sigilo: os valores dos lances são visíveis a todos, o nome dos compradores concorrentes aparece como `"OCULTO"` e os fornecedores do leilão veem os nomes |
| D15 | Leilão conjunto já na v1: várias ofertas do mesmo produto num lote, um pedido temporário por oferta e o valor vencedor rateado entre elas. Era a ADR 0002 |
| D23 | Todo final publica `negociacao_fechada`; o Pedidos cancela os pedidos temporários que não estão nas alocações, sem tópico de liberação |
| D28 | O lance é o valor total do lote, e não o preço unitário (regras P5 e P10 do professor); na venda direta, a proposta continua sendo o preço unitário |
| D32 | Sem regra de "líder": quem tem o melhor lance pode cobrir o próprio lance, respeitando o incremento mínimo |
| D33 | O Mercado forma o lote pela sugestão de leilão e publica `leilao_iniciado`; a Negociação abre o leilão com o mesmo `negociacaoId` (decisão do grupo) |
| D43 | Nenhuma proposta da venda direta passa do preço da oferta, como no modelo de ofertas do eBay, o que mantém o resultado dentro do preço máximo que o Mercado conferiu ao abrir a direta |
| D49 e D50 | A Negociação grava no `public` do grupo de Banco e não cria nem altera tabelas (GRP-006 e GRP-007) |
| D61 | O CA-58 (p95 de leitura com 200 usuários) fica como não atendido na entrega (seção 14) |

As ADRs 0001 (dinheiro) e 0002 (leilão conjunto), de 13/11, foram incorporadas às D9 e D15 da ESP em 03/12 (commit `4d9947b`), e os arquivos saíram de `docs/negociacao/adr/`.

---

## 13. Observabilidade

| Item | Nos três |
|---|---|
| Métricas | `/metrics` no formato Prometheus, com `http_requests_total` e `http_request_duration_seconds` do kit, mais as métricas próprias de cada serviço (eventos consumidos, outbox pendente) |
| Rastreio | OpenTelemetry; o `traceparent` segue nos cabeçalhos Kafka de um serviço para o outro |
| Logs | Com `correlationId` em toda requisição e evento |
| Prontidão | `/health/ready` de cada serviço confere banco e tópicos; o gateway agrega os serviços, e, desde 10/12, o `/health/ready` público mostra só o resumo |

---

## 14. Limitações conhecidas

| Item | Efeito |
|---|---|
| Schemas `mercado` e `negociacao` provisórios | Parte dos dados repete o `public`. No `mercado`, até as migrations que o grupo de Banco vai fazer (BDSD#12); no `negociacao`, a Negociação enxuga depois da apresentação e o Banco aplica a migração (BDSD#13) |
| Id da oferta diferente no `public.fornecimento` e nos eventos | A Negociação grava a ligação entre os dois ids em `fornecimentos.fornecimento_oferta` (D60); o `INSERT` nessa tabela para o `svc_negociacao` veio na migração 019 do Banco, em 10/12 |
| p95 de leitura da Negociação acima do limite sob carga (NEG-CA-58, não atendido; D61 da ESP) | No modelo do Banco, medido em 10/12 na demo local: lances com p95 de 93 ms e nenhum 5xx, mas leituras com p95 de 1,18 s no roteiro completo do k6 e de 502 a 611 ms num ciclo curto só de leituras (200 usuários por 30 s). Sem carga, a lista leva de 16 a 41 ms e o detalhe de 5 a 8 ms, o que aponta para espera sob carga (provavelmente o pool de 5 conexões por réplica); a causa não foi confirmada. No NEG-CA-57, a retomada depois de religar as réplicas passou a contar do `/health/ready` e ficou em 0,3 s (1,6 a 2,3 s contando do comando); o encerramento com as réplicas no ar não foi medido de novo no modelo do Banco |
| Teste de carga não executado na AWS | Sem medida de desempenho com muitos usuários no ambiente real |
| Negociação recém-aberta responde 404 por alguns segundos (#65) | A Negociação recebe a negociação por evento do Mercado. Logo depois do `POST /api/v1/mercado/negociacoes`, as rotas de `/api/v1/negociacoes/{id}` podem responder 404 "Negociação não encontrada", sem o aviso de espera que o Mercado dá desde a v0.21 (#62); a nova tentativa responde 200 |
| Pedido temporário cancelado sem comprador fica na lista de pedidos (#66) | É regra da v1: o pedido nasce temporário e sem comprador na abertura e é cancelado quando a negociação fecha sem ele (regra do professor na §2.2; D23 da ESP-NEG-001; §2.1 da ESP-PED-001). Leilão deserto e venda direta recusada deixam, por isso, pedidos `CANCELADO` sem comprador na lista do fornecedor e do administrador da empresa |
| Mercado: produtos gravados direto no banco, fora da API de Produtos | O Mercado só conhece um produto pelo `produto_cadastrado` (a leitura do `public` está desligada, DG-72); esses produtos dão `404 PRODUTO_NAO_ENCONTRADO` na vitrine e no balanço (F-27 do QA) até serem cadastrados pela API, com unidade do contrato |
| Mercado: duração do leilão em minutos só com um fornecedor elegível | Com vários fornecedores, a duração mínima é 1 h, porque a sugestão no banco guarda horas inteiras (DG-73) |
| Token revogado aceito até expirar | Validação local do token nos três |
| Outbox, eventos processados e auditoria sem limpeza | As tabelas crescem com o uso |

---

## 15. Divergências entre o planejado e o implementado

| Planejado | Implementado | Motivo |
|---|---|---|
| Cada serviço com o próprio schema, criado por migração própria | Tabelas criadas pelas migrations do BDSD; Negociação e Pedidos no `public` | Modelo único do grupo de Banco e permissões do RDS |
| `LEILAO_REVERSO` como modo de negociação | Vitrine pelo menor preço no Mercado | Definição do professor |
| Quantidades decimais | Inteiras nos três | Colunas `INT` do modelo do banco |
| Mercado gravar uma tabela `public.mercado` | Não entrou | Decisão do grupo de Banco (BDSD#12) |
| Fluxo completo validado na AWS | Fluxo validado na AWS até o frete selecionado (10/12 pela API e 13/12 pelo portal); a entrega ainda não foi conferida | Depende da Logística e da transportadora no ambiente |

---

## 16. Pendências com outros grupos

| Grupo | Pendência | Afeta |
|---|---|---|
| Banco de Dados | Migrations que enxugam o schema provisório `mercado`, quando o serviço passar a usar o `public` | Mercado (BDSD#12, fechada em 09/12) |
| Fornecimento | Corrigir a documentação que atribui ao Mercado a gravação de `public.fornecimento` | Mercado |
| UX | Dois detalhes nas telas do Mercado: o "Preço inicial" do detalhe do leilão aparece "/ kg", mas é o valor do lote inteiro; e a dica de quantidade do aceite fala em 2 casas decimais, mas a API aceita só inteiros (DG-71). Os demais erros vistos em 13/12 foram corrigidos em 14/12 (UI-UX#35, commit `e161846` do portal): preço, situação da demanda, fornecedor e datas nas telas do Mercado, 422 do Pedidos no proxy e duração em minutos no aceite | Mercado |
| Produtos | Cadastrar pela API os produtos gravados direto no banco (F-27 do QA), com unidade KG, TON, UN, CX ou L, para que o `produto_cadastrado` chegue ao Mercado | Mercado |
| Logística | Conferir na AWS a entrega até `ENTREGUE` (o pedido `f3c7115d` tem coleta prevista para 14/12) | Pedidos |
| Banco de Dados, Infra e Logística | Limpar os dados de teste da AWS; os pedidos de teste do QA já têm frete aberto (issue #63) | Pedidos |
| QA | Reteste sobre as versões atuais das especificações. Na Negociação, o NEG-CA-60 (#57) exige acesso ao banco com o `svc_negociacao`, e os NEG-CA-55, 56, 59 e 61 não foram repetidos no modelo do grupo de Banco | Os três |

Resolvida desde 07/12: empresas em `public.empresa` e usuários na AWS (issue #55 e Identity-Service#40 fechadas; logins de comprador e vendedor funcionando em 10/12); botão "Comprar" na vitrine e preço anunciado fora da lista de propostas da venda direta (UI-UX#38, fechada em 14/12).

---

## 17. Referências

- Especificações: [`docs/mercado/requisitos.md`](mercado/requisitos.md), [`docs/negociacao/requisitos.md`](negociacao/requisitos.md), [`docs/pedidos/requisitos.md`](pedidos/requisitos.md)
- Relatórios dos serviços: [`docs/mercado/relatorio-geral.md`](mercado/relatorio-geral.md), [`docs/pedidos/relatorio-geral.md`](pedidos/relatorio-geral.md), `services/negociacao-service/validacao/`
- Modelo de banco: <https://github.com/zzMaverick/BDSD>
- Kit de infraestrutura: <https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra> (`CONTRACTS.md`)
- Relatórios do QA: <https://github.com/AmandaBfa/AED---Processo-e-Artefato-SD->
- RFC 7807 (Problem Details for HTTP APIs); padrões *Transactional Outbox*, *Database per Service* e *Saga*, microservices.io

---

## Histórico de revisões

| Versão | Data | Mudança |
|---|---|---|
| 1.0 | 07/12/2026 | Primeira versão do relatório do grupo, consolidando os três serviços |
| 1.1 | 09/12/2026 | Ligação entre o `public.fornecimento` e a oferta gravada pela Negociação (D60) |
| 1.2 | 10/12/2026 | Negociação: testes de 10/12, parecer do QA pelo relatório final de 07/12 e `INSERT` do vínculo aplicado pelo Banco; enxugar o schema `negociacao` passa a ser tarefa da Negociação (§14 e §16) |
| 1.3 | 13/12/2026 | Negociação: uso de IA (§1.4), testes Node no deploy (§11.1), venda direta na AWS (§11.3 e §14), situação do CA-57 e do CA-58, não atendido pela D61 da ESP v1.15 (§12 e §14), e UI-UX#24 fechada (§16) |
| 1.4 | 13/12/2026 | Mercado: fluxo completo na AWS em 10/12 (§11.3), prontidão pelo domínio oficial (§13) e limitação de usuários na AWS removida (§14) |
| 1.5 | 13/12/2026 | Negociação: validação operacional (§11.1), principais decisões da ESP-NEG-001 e destino das ADRs 0001 e 0002 (§12) |
| 1.6 | 13/12/2026 | Pedidos: uso de IA (§1.4), testes manuais na AWS e fluxo completo pelo portal (§11.3), pendências com UX, Logística e Banco (§16); fluxo até `FRETE_SELECIONADO` |
| 1.7 | 13/12/2026 | Mercado: ESP-MRC-001 v0.23, com a duração do leilão em minutos no aceite que já fecha o lote (DG-73), testada na AWS em 13/12 |
| 1.8 | 14/12/2026 | Versão final. Mercado: testes de 14/12 (§11.1), fluxo completo pelo portal com leilão de 3 min (§11.3), limitações de produtos fora da API e da duração em minutos (§14) e pendências com UX e Produtos (§16) |
| 1.9 | 14/12/2026 | Negociação e Pedidos: relatório final do QA de 14/12 (§11.2), leilão, concorrência e isolamento testados pelo QA (§11.3), 404 logo depois da abertura (#65) e pedido temporário cancelado sem comprador (#66) (§14), reteste do QA e UI-UX#38 (§16) |
