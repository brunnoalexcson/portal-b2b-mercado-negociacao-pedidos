# Relatório Geral — Microsserviço de Pedidos

**Grupo:** Mercado, Negociação e Pedidos
**Sistema:** Portal B2B Distribuído (disciplina de Sistemas Distribuídos, 2026)
**Serviço:** `pedidos-service`
**Responsável:** Daniel Junio
**Especificação:** ESP-PED-001 v2.4
**Código:** commit `7dfc1ea` da `main`
**Data:** 07/12/2026
**Repositório:** <https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos> (`services/pedidos-service` e `docs/pedidos`)

---

## Como ler este relatório

Este relatório reúne, num documento só, o que o microsserviço de Pedidos faz, como foi construído, cada decisão tomada e como foi testado. Ele segue três regras:

1. **Toda decisão tem situação.** Aceita (vale e está implementada), Confirmada (aceita e confirmada pelo professor ou pelo grupo parceiro) ou Pendente (depende de resposta externa).
2. **Toda decisão aceita aponta onde está no código.** O campo "Evidência" traz o arquivo, a tabela ou o tópico.
3. **O que não foi feito está declarado.** A seção 15 lista as limitações, a seção 16 as divergências entre o planejado e o implementado, e a seção 13 diz o que não foi testado.

Os requisitos citados (RF, RN, RNF, CA) são os da [ESP-PED-001](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/docs/pedidos/requisitos.md), escrita no modelo ERS-LLM v1.2 do grupo de Teste e Qualidade. As decisões D-01 a D-12 e as regras do professor PROF-01 a PROF-05 estão no §13 da mesma especificação.

| Seção | Assunto |
|---|---|
| 1 e 2 | Objetivo, escopo e lugar do serviço no portal |
| 3 e 4 | Arquitetura e modelo de domínio |
| 5 a 7 | Requisitos, API REST e eventos |
| 8 a 11 | Segurança, persistência, falhas e observabilidade |
| 12 e 13 | Implantação, testes e validação |
| 14 | Registro de decisões (ADRs) |
| 15 a 17 | Limitações, divergências e pendências |

---

## 1. Introdução

### 1.1 Objetivo

O serviço registra o pedido que bloqueia o estoque de uma oferta enquanto ela está em negociação e acompanha esse pedido até a entrega:

- o pedido nasce **temporário, sem comprador**, quando a negociação abre;
- é **efetivado como venda** no fechamento com vencedor, ou **cancelado** sem ele;
- depois da venda, o comprador **informa o destino**, e os eventos da Logística levam o pedido até **entregue**.

### 1.2 Escopo entregue

| Item | Requisito |
|---|---|
| Cópia local de produtos e ofertas, a partir dos eventos de Produtos e Fornecimento | RF-01 |
| Um pedido temporário por oferta de cada negociação, sem duplicar | RF-02 |
| Acompanhamento da reserva de estoque feita pelo Fornecimento | RF-03 |
| Efetivação ou cancelamento no fechamento, validando o fechamento inteiro | RF-04 |
| Destino informado pelo comprador, com idempotência | RF-05 |
| Frete, troca de transportadora, frete indisponível e entrega | RF-06 |
| Consulta de pedidos e histórico, com visibilidade por empresa | RF-07 |
| Autenticação pelo token do Identity e autorização por perfil | RF-08 |
| Consumo seguro: validação, deduplicação, retentativas e fila de erros | RF-09 |
| Saúde, prontidão, métricas e erros inesperados | RF-10 |

### 1.3 Fora do escopo

- **Fora do portal na v1 (nenhum serviço faz):** nota fiscal, pagamento, comissão, cancelamento manual pelo comprador ou fornecedor, estorno de venda concluída.
- **De outros serviços:** matching e sugestão de leilão (Mercado); lances, vencedor e rateio (Negociação); reservar, liberar e baixar estoque (Fornecimento); cotar, escolher transportadora e rastrear (Logística).
- **Decidido não fazer:** criar pedido por HTTP, mudar status por HTTP, pedido com vários itens ou vários fornecedores, notificação ativa (e-mail, push, WebSocket).

---

## 2. Contexto

### 2.1 O Portal B2B

O portal liga compradores e fornecedores de produtos do agronegócio. Cada parte do fluxo é um microsserviço de um grupo da turma, e eles conversam por eventos num cluster Kafka (Redpanda). O banco é um PostgreSQL único (RDS na AWS), com o modelo mantido pelo grupo de Banco de Dados. O login é do serviço de Autenticação (Identity), que emite tokens JWT.

### 2.2 Papel de Pedidos no fluxo

Pedidos cobre os passos 7 a 10 do fluxo principal.

| Passo | Quem age | O que acontece | Efeito em Pedidos |
|---|---|---|---|
| 1 | Fornecimento | Publica as ofertas | Guarda cópia local da oferta |
| 2 a 5 | Demanda, Mercado, Negociação | Definem a negociação | — |
| 6 | Negociação | Abre leilão ou negociação direta e pede um pedido temporário por oferta | Recebe `pedido_temporario_solicitado` |
| 7 | **Pedidos** | Cria o pedido `CRIADO`, sem comprador | Publica `pedido_criado` |
| 7 | Fornecimento | Reserva o estoque ou recusa | Reserva `CONFIRMADA`, ou pedido `CANCELADO` |
| 8 | Negociação | Fecha com vencedor, ou sem venda | `VENDA_CONCLUIDA` para os alocados; `CANCELADO` para os demais |
| 9 | Comprador | Informa o destino pela API | `AGUARDANDO_FRETE` |
| 9 | Logística | Cota e seleciona o frete | `FRETE_SELECIONADO` |
| 10 | Logística | Conclui a entrega | `ENTREGUE` |

### 2.3 Regras definidas pelo professor

| ID | Regra | Onde entra |
|---|---|---|
| PROF-01 | Ao abrir o leilão ou a negociação direta, o estoque é bloqueado por um pedido temporário, ainda sem comprador. Sem lance ou sem acordo, o pedido é cancelado e o estoque volta; com vencedor, é efetivado | ADR-003 |
| PROF-02 | A venda é concluída quando o leilão fecha, não na entrega | ADR-005 |
| PROF-03 | Leilão conjunto: várias ofertas do mesmo produto num lote, lance no lote inteiro, valor rateado | ADR-004 |
| PROF-04 | O estoque é controlado por oferta, não por produto | Chave `fornecimentoId` |
| PROF-05 | Se um parceiro não estiver pronto, a apresentação usa eventos de teste no formato combinado | Roteiros de demonstração e testes |

---

## 3. Arquitetura

### 3.1 Visão geral

```text
                      +----------------------------------------------+
 Negociação  ------>  |                                              |
 Produtos    ------>  |   pedidos-service  (app1 e app2)             |
 Fornecimento ----->  |   consumidor Kafka -> regras -> repositório  | ----> pedido_criado
 Logística   ------>  |   API REST         -> regras -> repositório  | ----> pedido_atualizado
                      |   publicador da outbox, reconciliador        | ----> pedidos.dlt
 Portal -> ALB/gateway -> /api/v1/pedidos  (JWT do Identity)         |
 Identity    --JWKS-> |                                              |
                      +----------------------+-----------------------+
                                             |
                              PostgreSQL 17 (modelo do BDSD)
                    public.pedido, pedidos.pedido_temporario, pedidos.*
```

Duas réplicas iguais rodam atrás do balanceador. Elas não guardam estado em memória: tudo passa pelo banco, e o Kafka distribui as partições entre os consumidores do mesmo grupo (`pedidos-service-v1`).

### 3.2 Responsabilidades

| Pedidos faz | Pedidos não faz |
|---|---|
| É dono do ciclo de vida do pedido | Não decide vencedor nem preço final |
| Publica uma mensagem por versão nova do pedido | Não movimenta estoque |
| Guarda histórico e auditoria | Não escolhe transportadora nem calcula frete |
| Restringe a visão por empresa | Não autentica usuário (só valida o token) |
| Rejeita, sem efeito parcial, fechamento incompatível | Não cancela venda depois de concluída |

A única chamada síncrona a outro serviço é a busca das chaves públicas (JWKS) no Identity, com cache.

### 3.3 Stack

| Camada | Tecnologia | Versão |
|---|---|---|
| Linguagem | Python | 3.12 |
| API | FastAPI, Starlette, Uvicorn, Pydantic | 0.162.5, 1.10.0, 0.54.0, 2.14.3 |
| Banco | PostgreSQL com psycopg 3 e pool de até 5 conexões | 17 (RDS), psycopg 3.3.9 |
| Mensageria | Kafka (Redpanda) com aiokafka | aiokafka 0.15.0 |
| Token | PyJWT com cryptography (RS256) | 2.15.1, 50.0.2 |
| Valores | `Decimal` com simplejson | 3.20.2 |
| Observabilidade | prometheus-client, OpenTelemetry com exportador OTLP e IDs do X-Ray | 0.26.0, 1.45.2 |
| Contêiner | `python:3.12-slim`, usuário sem root (65532) | |
| CI/CD | GitHub Actions, Trivy, Amazon ECR, SSM | |
| Testes | pytest, httpx, jsonschema; Node para o cliente de UX | pytest 9.2.0, Node 24 |

As versões são exatas em `requirements.txt`, e a especificação proíbe outras dependências.

### 3.4 Organização do código

O código segue portas e adaptadores: as regras não conhecem banco, broker nem relógio. Isso permite rodar os 39 critérios de aceitação em memória, com dublês, e trocar o banco sem mexer nas regras (o que aconteceu na adaptação ao modelo do BDSD, ADR-021).

```text
services/pedidos-service/
├── app/
│   ├── portas.py         # EventBus, Clock, PedidosRepositorio, ChavesPublicas
│   ├── main.py           # create_app, reconciliar, criar_app_real, logs JSON
│   ├── servico.py        # handlers de cada tópico e da API-07, métricas
│   ├── dominio.py        # regras puras: criação, peso, valor, transições, frete
│   ├── contratos.py      # validação dos eventos e montagem das mensagens publicadas
│   ├── http.py           # rotas, JWT, erros RFC 7807, correlação, idempotência
│   ├── jsonio.py         # JSON com Decimal
│   └── adaptadores/
│       ├── postgres.py   # repositório no modelo do BDSD
│       ├── kafka.py      # consumidor, outbox, publicador e fila de erros
│       ├── jwks.py       # chaves públicas do Identity
│       └── telemetria.py # OpenTelemetry e traceparent
├── migracoes/bdsd/       # cópia do baseline e das migrations 005, 009 e 012, para teste e demonstração
├── tests/                # aceitação, contratos, PostgreSQL, Kafka, fluxo completo
├── validacao/            # validação operacional e gerador dos exemplos de contrato
├── demo/                 # banco, emissor de token e gateway da demonstração local
├── integracoes/ux/       # cliente HTTP para as telas do grupo de UX
├── Dockerfile, compose.demo.yml, compose.pedidos.yml
└── apresentar.ps1, simular.ps1, consertar-docker.ps1
```

| Porta | O que abstrai | Adaptador real | Dublê nos testes |
|---|---|---|---|
| `EventBus` | Assinar tópicos e publicar dentro da transação | `KafkaEventBus` com outbox | Barramento em memória |
| `Clock` | Hora atual e espera entre tentativas | Relógio do sistema | Relógio controlado |
| `PedidosRepositorio` | Pedidos, histórico, auditoria, pendências, idempotência, eventos processados | PostgreSQL | Repositório em memória |
| `ChavesPublicas` | Chave pública pelo `kid` | JWKS do Identity | Chave de teste |

---

## 4. Modelo de domínio

### 4.1 O pedido

| Grupo de dados | Campos | Origem |
|---|---|---|
| Identificação | `pedidoId` (UUID gerado), `negociacaoId`, `fornecimentoId`, `tipoNegociacao` | Solicitação da Negociação |
| Partes | `fornecedorId`, `compradorId` (nulo até a venda) | Solicitação; comprador do fechamento |
| Produto e carga | `produtoId`, `produtoNome`, `quantidade`, `unidade`, `tipoTransporte`, `pesoKg`, `origem` | Produto e oferta, gravados na criação |
| Valores | `valorUnitario`, `valorTotal` | Oferta no temporário; alocação na venda, sem recálculo |
| Entrega | `destino`, `dataEntregaDesejada`, `frete`, `ocorrenciaFrete`, `entregueEm` | Comprador e Logística |
| Situação | `status`, `reservaSituacao`, `motivoCancelamento`, `versao` | Regras |
| Datas | `criadoEm`, `atualizadoEm`, `vendidoEm` | Relógio |

A solicitação de frete guarda qual é a vigente de cada pedido, se ela recebeu "frete indisponível" e todas as seleções aplicadas. Registros auxiliares guardam solicitações à espera de produto ou oferta, negociações já encerradas e entregas que chegaram antes da seleção.

### 4.2 Estados e transições

```text
             reserva recusada / fechamento sem o pedido
   CRIADO ------------------------------------------------> CANCELADO
     |  reserva confirmada (continua CRIADO)
     |  fechamento com o pedido alocado
     v
 VENDA_CONCLUIDA --destino--> AGUARDANDO_FRETE --frete--> FRETE_SELECIONADO --entrega--> ENTREGUE
                                                            |  ^
                                                            +--+ troca de frete (nova versão)
```

| Estado atual | Evento ou comando | Próximo estado |
|---|---|---|
| — | `pedido_temporario_solicitado` (produto e oferta conhecidos, negociação aberta) | `CRIADO`, reserva `PENDENTE`, versão 1 |
| `CRIADO`, reserva `PENDENTE` | `estoque_atualizado` `RESERVA` | `CRIADO`, reserva `CONFIRMADA` |
| `CRIADO`, reserva `PENDENTE` | `reserva_estoque_recusada` | `CANCELADO`, reserva `RECUSADA` |
| `CRIADO`, reserva `CONFIRMADA` | `negociacao_fechada` `ENCERRADO` com o pedido alocado | `VENDA_CONCLUIDA` |
| `CRIADO` | `negociacao_fechada` sem o pedido nas alocações | `CANCELADO`, reserva `ENCERRADA` |
| `VENDA_CONCLUIDA` | `PUT /destino` do comprador | `AGUARDANDO_FRETE` |
| `AGUARDANDO_FRETE` | `frete_selecionado` da solicitação vigente | `FRETE_SELECIONADO` |
| `FRETE_SELECIONADO` | `frete_selecionado` com tentativa maior ou de nova solicitação | `FRETE_SELECIONADO`, versão nova |
| `FRETE_SELECIONADO` | `entrega_concluida` da seleção vigente | `ENTREGUE` |
| `AGUARDANDO_FRETE`, `FRETE_SELECIONADO` | `frete_indisponivel` | Sem mudança; a Logística abre nova cotação |
| `CANCELADO`, `ENTREGUE` | Qualquer | Sem mudança (estados finais) |

Motivos de cancelamento: `ESTOQUE_INSUFICIENTE` e `FORNECIMENTO_INEXISTENTE` (vindos do Fornecimento), `FORA_DO_LOTE` (fechamento com vencedor sem este pedido) e `NEGOCIACAO_SEM_VENDA` (leilão deserto, recusado ou expirado).

### 4.3 Regras de negócio principais

A especificação tem 29 regras (RN-01 a RN-29). As que mais definem o comportamento:

| Tema | Regra |
|---|---|
| Unicidade | No máximo um pedido por `(negociacaoId, fornecimentoId)`. Solicitação repetida com os mesmos dados não duplica; com dados diferentes, é registrada como conflito (RN-02) |
| Espera por dados | Se o produto ou a oferta ainda não existem, a solicitação fica pendente e é reavaliada quando eles chegam ou a cada 60 s (RN-06) |
| Peso | `KG` usa a quantidade; `TON` multiplica por 1000; `UN`, `CX` e `L` usam o peso unitário do produto. Sem peso unitário, a solicitação fica pendente (RN-03) |
| Valor | No temporário, quantidade × preço da oferta, arredondado em 2 casas. Na venda, os valores da alocação, sem recálculo (RN-04, RN-09) |
| Fechamento | Toda alocação precisa apontar para um pedido da negociação, em `CRIADO`, com reserva confirmada, mesma oferta, fornecedor e quantidade. Se uma falhar, nada muda e a mensagem vai para a fila de erros (RN-08) |
| Concorrência | Criação e fechamento da mesma negociação são serializados: nunca sobra pedido `CRIADO` de negociação encerrada (RN-13) |
| Destino | Só o comprador do pedido informa, e só em `VENDA_CONCLUIDA`. Repetir o mesmo destino responde 200 sem versão nova; outro destino responde 409 (RN-14) |
| Frete | Só vale com o pedido aguardando ou com frete selecionado. Uma solicitação vigente por pedido; tentativa maior substitui; entrega antes da seleção é guardada (RN-18 a RN-21) |
| Frete indisponível | Não cancela a venda e não cria versão; a Logística abre nova rodada (RN-22) |
| Versão | Toda mudança incrementa a versão, grava histórico e publica exatamente um `pedido_atualizado` (RN-28) |
| Requisição recusada | Qualquer 4xx ou 5xx não altera estado, não memoriza idempotência e não publica nada (RN-29) |

### 4.4 Formatos

Valores monetários e quantidades usam `Decimal` do início ao fim, nunca ponto flutuante. Instantes são UTC com milissegundos (`2026-11-20T12:00:00.000Z`) e exigem fuso. A cidade tem de 1 a 255 caracteres, com os espaços das pontas removidos, e a UF tem duas letras maiúsculas.

---

## 5. Requisitos funcionais

| RF | O que faz | Critérios de aceitação |
|---|---|---|
| RF-01 | Manter as cópias de produto e oferta | CA-01 a CA-03 |
| RF-02 | Criar o pedido temporário | CA-04 a CA-10 |
| RF-03 | Acompanhar a reserva | CA-11 a CA-14 |
| RF-04 | Efetivar ou cancelar no fechamento | CA-15 a CA-19 |
| RF-05 | Informar o destino | CA-20 a CA-23 |
| RF-06 | Registrar frete e entrega | CA-24 a CA-28 |
| RF-07 | Consultar pedidos e histórico | CA-29 a CA-31 |
| RF-08 | Autenticar e autorizar | CA-32 e CA-33 |
| RF-09 | Consumir com segurança | CA-34 a CA-37 |
| RF-10 | Saúde e erros inesperados | CA-38 e CA-39 |

Os requisitos estão escritos no formato EARS, e os 39 critérios em Gherkin, sobre uma massa de teste comum: três ofertas de milho em Goiás, um comprador, outra empresa e o suporte. Os requisitos não funcionais estão na seção 13.4.

---

## 6. API REST

Porta 8107. Documentação interativa em `/docs`. Respostas em JSON, campos em camelCase.

### 6.1 Rotas

| ID | Método e rota | Quem pode | Sucesso |
|---|---|---|---|
| API-01 | `GET /health` | Público | 200 `{"status":"up"}` |
| API-02 | `GET /health/ready` | Público | 200 `{"status":"ready"}`, ou 503 se banco, migrations, permissões ou tópicos faltarem |
| API-03 | `GET /metrics` | Público (rede interna) | 200, formato Prometheus |
| API-04 | `GET /api/v1/pedidos` | Comprador, fornecedor, administrador da empresa, suporte | 200, lista paginada |
| API-05 | `GET /api/v1/pedidos/{pedidoId}` | Idem | 200, detalhe |
| API-06 | `GET /api/v1/pedidos/{pedidoId}/historico` | Idem | 200, versões do pedido |
| API-07 | `PUT /api/v1/pedidos/{pedidoId}/destino` | Só o comprador | 200, detalhe em `AGUARDANDO_FRETE` |

A lista aceita `page` (padrão 1), `size` (1 a 100, padrão 10), `status` e `negociacaoId`. Parâmetro desconhecido ou repetido responde 422. Cada item traz `pedidoId`, `negociacaoId`, `fornecimentoId`, `compradorId`, `fornecedorId`, `produtoNome`, `status`, `valorTotal` e `criadoEm`. O `valorTotal` não inclui o frete.

### 6.2 Quem vê o quê

| Perfil (`active_scope`) | Lista e detalhe | Informar destino |
|---|---|---|
| `BUYER` | Pedidos em que a empresa é a compradora | Sim, nos próprios pedidos |
| `SUPPLIER` | Pedidos em que a empresa é a fornecedora | Não (403) |
| `TENANT_ADMIN` | Os dois casos acima | Não (403) |
| Suporte (`PLATFORM_ADMIN`) | Todos, só leitura | Não (403) |
| `CARRIER` | Nada (403) | Não (403) |

O pedido temporário não tem comprador, então o comprador não o vê. Pedido de outra empresa responde 404, sem revelar que existe.

### 6.3 Exemplo: informar o destino

```http
PUT /api/v1/pedidos/32000000-0000-4000-8000-000000000001/destino
Authorization: Bearer <token>
Idempotency-Key: destino-p1
Content-Type: application/json

{"cidade": "Anápolis", "uf": "GO", "dataEntregaDesejada": "2026-11-27"}
```

Resposta 200: o detalhe do pedido com `status` `AGUARDANDO_FRETE`, `destino` e `dataEntregaDesejada` preenchidos, e `versao` 4. O serviço publica `pedido_atualizado`, que libera a cotação na Logística.

### 6.4 Erros

Todo erro de negócio sai em `application/problem+json` (RFC 7807), com `type`, `title`, `status`, `codigo`, `detail`, `instance`, `correlationId` e `timestamp`.

| Código | HTTP | Quando |
|---|---|---|
| `TOKEN_INVALIDO` | 401 | Token ausente, malformado, sem `kid`, com algoritmo diferente de RS256, assinatura inválida, emissor ou audiência errados, expirado |
| `CONTEXTO_NAO_SELECIONADO` | 403 | Token de login sem empresa escolhida (`tenant_id` nulo ou `view_mode` diferente de `SINGLE`) |
| `ACESSO_NEGADO` | 403 | Perfil sem permissão na rota |
| `PEDIDO_NAO_ENCONTRADO` | 404 | Pedido inexistente ou de outra empresa |
| `TRANSICAO_INVALIDA` | 409 | Destino em estado que não permite, ou destino diferente do já gravado |
| `IDEMPOTENCIA_CONFLITO` | 409 | Mesma `Idempotency-Key` com outro corpo |
| `VALIDACAO_INVALIDA` | 422 | ID, parâmetro, cabeçalho ou corpo fora do formato; data de entrega no passado |
| `ERRO_INTERNO` | 500 | Falha não prevista |
| `DEPENDENCIA_INDISPONIVEL` | 503 | Banco ou chaves públicas indisponíveis |

Quando mais de um erro se aplica, vale o primeiro desta ordem: token, contexto, perfil, formato, visibilidade, idempotência, regras do destino. Por isso o serviço valida o corpo por conta própria, em vez de deixar o FastAPI responder 422 antes da autenticação.

### 6.5 Correlação e idempotência

- `X-Correlation-Id` (1 a 128 caracteres de `[A-Za-z0-9._-]`) volta em toda resposta, nos erros e nos eventos causados pela requisição. Ausente ou inválido, o serviço gera um UUID.
- `Idempotency-Key` no `PUT /destino`: a mesma chave com o mesmo corpo devolve a mesma resposta sem efeito novo; com outro corpo, 409. Só respostas 2xx são memorizadas, por 24 h, na mesma transação da mudança. Duas requisições simultâneas com a mesma chave são serializadas.

---

## 7. Integração por eventos

### 7.1 Envelope

Todo evento, consumido ou publicado, tem o envelope do kit da turma: `eventId` (UUID), `eventType` (igual ao tópico), `eventVersion` (`"1.0"`), `timestamp`, `source`, `correlationId`, `aggregateId` e `payload`. Campos a mais no `payload` são aceitos e ignorados. Os schemas JSON e um exemplo de cada tópico estão em [`docs/pedidos/contratos/`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/tree/main/docs/pedidos/contratos).

### 7.2 Eventos consumidos

| Tópico | Produtor | Chave | Efeito |
|---|---|---|---|
| `pedido_temporario_solicitado` | Negociação | `negociacaoId` | Cria o pedido temporário |
| `negociacao_fechada` | Negociação | `negociacaoId` | Conclui a venda ou cancela |
| `produto_cadastrado`, `produto_atualizado` | Produtos | `produtoId` | Cópia do produto |
| `fornecimento_criado` | Fornecimento | `fornecimentoId` | Cópia da oferta |
| `estoque_atualizado` | Fornecimento | `fornecimentoId` | Confirma a reserva; liberação e baixa só vão para a auditoria |
| `reserva_estoque_recusada` | Fornecimento | `pedidoId` | Cancela o pedido |
| `solicitacao_frete_criada` | Logística | `solicitacaoFreteId` | Registra a solicitação vigente |
| `frete_selecionado` | Logística | `pedidoId` | Frete selecionado ou trocado |
| `entrega_concluida` | Logística | `pedidoId` | Pedido entregue |
| `frete_indisponivel` | Logística | `pedidoId` | Registra a ocorrência, sem cancelar |

Antes de qualquer efeito, a mensagem é validada: envelope completo, `source` igual ao produtor esperado, `aggregateId` igual à chave, campos obrigatórios com tipo e domínio certos. IDs de negociação, oferta, fornecedor, produto e comprador são UUID, e a quantidade do pedido temporário é inteira, porque são colunas do banco do BDSD.

### 7.3 Eventos publicados

| Tópico | Quando | Chave | Quem usa |
|---|---|---|---|
| `pedido_criado` | Pedido temporário criado | `pedidoId` | Fornecimento reserva o estoque; Logística ignora (sem comprador) |
| `pedido_atualizado` | Cada versão nova, a partir da 2 | `pedidoId` | Negociação (situação da reserva), Fornecimento (liberação e baixa), Logística (cotação a partir de `AGUARDANDO_FRETE`) |
| `pedidos.dlt` | Mensagem rejeitada | Chave original | Operação e QA |

O `pedido_atualizado` sempre traz `pedidoId`, `negociacaoId`, `fornecimentoId`, `status`, `statusAnterior`, `reservaSituacao` e `versao`. Conforme o status, acrescenta o motivo do cancelamento, o comprador e os valores da venda, os dados de carga com origem e destino (o que a Logística precisa para cotar), o frete ou a data de entrega.

### 7.4 Fluxo de um leilão com três ofertas

| # | Mensagem | O que Pedidos faz |
|---|---|---|
| 1 | 3 × `pedido_temporario_solicitado` | Cria P1, P2 e P3 em `CRIADO`; publica 3 × `pedido_criado` |
| 2 | 3 × `estoque_atualizado` `RESERVA` | Reserva `CONFIRMADA` nos três; publica 3 × `pedido_atualizado` |
| 3 | `negociacao_fechada` `ENCERRADO`, alocando P1 e P2 | P1 e P2 em `VENDA_CONCLUIDA`; P3 em `CANCELADO` (`FORA_DO_LOTE`); tudo numa transação |
| 4 | `PUT /destino` em P1 | P1 em `AGUARDANDO_FRETE` |
| 5 | `solicitacao_frete_criada` e `frete_selecionado` | P1 em `FRETE_SELECIONADO` |
| 6 | `entrega_concluida` | P1 em `ENTREGUE` |

O histórico de P1 fica com seis versões: `CRIADO`, `CRIADO` (reserva confirmada), `VENDA_CONCLUIDA`, `AGUARDANDO_FRETE`, `FRETE_SELECIONADO` e `ENTREGUE`. Esse é o fluxo do teste `test_fluxo_real.py`, que roda a cada deploy.

### 7.5 Garantias de entrega

| Item | Como | Decisão |
|---|---|---|
| Publicação | Outbox na mesma transação da mudança; publicador separado | ADR-011 |
| Produtor | `acks=all` e idempotência habilitada | ADR-011 |
| Ordem | Chave de partição `pedidoId`; a outbox só envia a versão seguinte de um pedido depois da anterior | ADR-014 |
| Consumo repetido | `(source, eventId)` registrado na mesma transação do efeito; repetição de negócio reconhecida pelos campos | ADR-012 |
| Confirmação do offset | Manual, só depois do efeito gravado ou da mensagem enviada à fila de erros | ADR-012 |
| Falha no processamento | 3 tentativas, com espera de 1 s e 2 s, depois `pedidos.dlt` | ADR-013 |
| Banco fora | O offset não é confirmado; a mensagem é reentregue a cada 5 s | ADR-013 |

---

## 8. Segurança

| Tema | Como foi feito |
|---|---|
| Autenticação | JWT RS256 do Identity, validado localmente com a chave pública do JWKS (pelo `kid`). Emissor `identity-service`, audiência `b2b-platform`, expiração sem tolerância. Algoritmo diferente de RS256, inclusive `none`, é recusado |
| Contexto | Token de login sem empresa escolhida não acessa pedidos (`CONTEXTO_NAO_SELECIONADO`). O suporte dispensa o contexto e só consulta |
| Autorização | Por perfil (`active_scope`) e por empresa (`tenant_id`), antes da paginação. Pedido de outra empresa responde 404 |
| Banco | Usuário próprio (`svc_pedidos`). No schema `pedidos`, histórico e auditoria só aceitam `SELECT` e `INSERT`: nem o próprio serviço altera ou apaga o passado |
| Segredos | A fila de erros troca por `[omitido]` campos como `token`, `senha`, `authorization` e `secret`. O token nunca vai para log nem para evento |
| Kafka | TLS com usuário e senha (SASL/SCRAM-SHA-256) quando a Infra liga o cluster seguro; o certificado do broker é verificado |
| Imagem | Usuário sem root; o deploy para se o Trivy achar vulnerabilidade crítica com correção |
| Entrada | Corpo, parâmetros e cabeçalhos validados pelo próprio serviço, com limites de tamanho; texto com caractere inválido vai para a fila de erros |

---

## 9. Persistência e consistência

### 9.1 Onde cada dado fica

O schema é do grupo de Banco de Dados (repositório `zzMaverick/BDSD`, baseline DR-BD-002 e migrations `005_pedidos`, `009_pedido_temporario` e `012_produto_detalhe`). Pedidos não cria tabelas nem roda migrations.

| Dado | Tabela | Acesso de `svc_pedidos` |
|---|---|---|
| Pedido antes da venda | `pedidos.pedido_temporario` (único por negociação e oferta) | Leitura e escrita |
| Pedido vendido | `public.pedido`, com o mesmo id; a linha temporária é apagada | Leitura e escrita |
| Histórico de versões | `pedidos.pedido_historico` | Só leitura e inserção |
| Auditoria, destino, frete, pendências e retrato do pedido para a API | `pedidos.audit_log`, em registros `ESTADO_*` (vale o mais recente) | Só leitura e inserção |
| Endereço de destino | `public.endereco`, ligado ao comprador, tipo `ENTREGA` | Leitura e escrita |
| Outbox, eventos processados, idempotência | `pedidos.outbox`, `pedidos.processed_events`, `pedidos.idempotency_keys` | Leitura e escrita |
| Produto, peso, oferta, negociação, origem | `public.produto`, `produtos.produto_detalhe`, `public.fornecimento` (achado pelo vínculo `fornecimentos.fornecimento_oferta`), `public.processo_negociacao`, `public.endereco` do fornecedor | Leitura |

O cancelamento antes da venda apaga a linha temporária, mas a consulta continua mostrando o pedido `CANCELADO`, a partir da auditoria.

### 9.2 Consistência

- **Dentro do serviço:** cada mensagem ou requisição é uma transação. A mudança do pedido, o histórico, a auditoria, a mensagem na outbox e o registro do evento processado entram juntos ou não entram.
- **Entre serviços:** consistência eventual, por eventos, sem transação distribuída. A reserva de estoque é uma saga coreografada: o `pedido_criado` pede a reserva, a resposta do Fornecimento confirma ou cancela, e o `pedido_atualizado` libera ou dá baixa.
- **Concorrência:** uma trava por negociação (`pg_advisory_xact_lock`) serializa criação e fechamento. A unicidade por negociação e oferta impede pedido duplicado entre as duas réplicas. A outbox usa `FOR UPDATE SKIP LOCKED`, para as réplicas não enviarem a mesma mensagem ao mesmo tempo.

---

## 10. Tratamento de falhas

| Falha | Comportamento |
|---|---|
| Mensagem inválida | Vai na hora para `pedidos.dlt` com `EVENTO_INVALIDO`, sem efeito e sem marcar como processada |
| Fechamento incompatível | `pedidos.dlt` com `FECHAMENTO_INCOMPATIVEL`, sem efeito parcial; um fechamento corrigido depois é aplicado |
| Oferta com fornecedor, produto ou unidade diferente da solicitação | `pedidos.dlt` com `CONTRATO_DIVERGENTE` |
| Erro inesperado no processamento | 3 tentativas; depois `pedidos.dlt` com `TENTATIVAS_ESGOTADAS` |
| Banco indisponível | O consumidor não confirma o offset e tenta de novo; a API responde 503 |
| Broker indisponível | A API continua respondendo; as mensagens ficam na outbox e saem com espera crescente (1, 2, 4, 8 e 16 s, depois 30 s) |
| Produto ou oferta ainda não conhecidos | A solicitação fica pendente e é reavaliada quando eles chegam ou pelo reconciliador, a cada 60 s |
| Entrega antes da seleção do frete | Guardada e aplicada quando a seleção chegar |
| Reserva recusada | Pedido cancelado com o motivo do Fornecimento |
| Frete indisponível | A venda continua; a Logística abre nova cotação |
| Uma réplica cai | A outra segue: as partições são redistribuídas e o estado está no banco |

A mensagem na fila de erros traz a mensagem original (até 64 KiB, sem segredos), o código do erro, a classe da exceção e a tentativa em que falhou.

---

## 11. Observabilidade

| Recurso | Detalhe |
|---|---|
| Logs | Uma linha JSON por registro: `timestamp`, `level`, `service`, `correlationId`, `message` e, quando houver, `eventId`, `pedidoId`, `negociacaoId` e `codigo` |
| Métricas | `http_requests_total` e `http_request_duration_seconds` (padrão da Infra); `pedidos_eventos_consumidos_total` por tópico e resultado; `pedidos_pendencias` e `pedidos_pendencias_antigas`; `pedidos_outbox_pendentes` e `pedidos_outbox_idade_segundos` |
| Rastreamento | OpenTelemetry com IDs do X-Ray, enviado ao coletor da Infra por OTLP. O `traceparent` vai no cabeçalho das mensagens Kafka e fica gravado na outbox, então o rastro continua de um serviço para o outro |
| Saúde | `/health` diz que o processo está vivo; `/health/ready` confere banco, migrations, permissões e os 14 tópicos |

---

## 12. Implantação

### 12.1 Pipeline

O workflow [`deploy-pedidos.yml`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/.github/workflows/deploy-pedidos.yml) segue o modelo da Infraestrutura e roda a cada push na `main` que toca Pedidos:

1. testes do cliente de UX (Node);
2. suíte completa com PostgreSQL 17 e Redpanda, duas réplicas e gateway;
3. build da imagem com tag imutável (`run-N-commit`);
4. varredura do Trivy: vulnerabilidade crítica com correção interrompe o deploy;
5. envio ao Amazon ECR;
6. atualização da app1 pelo SSM, conferência de saúde e só então a app2.

Última execução: `47950651613`, commit `7dfc1ea`, imagem `run-13-7dfc1ea`, com sucesso nas duas instâncias.

### 12.2 Configuração

| Variável | Uso | Padrão |
|---|---|---|
| `DATABASE_URL` | Banco, com o usuário `svc_pedidos` | — |
| `KAFKA_BOOTSTRAP_SERVERS` | Broker | — |
| `KAFKA_GROUP_ID` | Grupo de consumo | `pedidos-service-v1` |
| `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_*`, `KAFKA_SSL_CAFILE` | Cluster seguro | `PLAINTEXT` |
| `JWKS_URL` | Chaves do Identity | `http://usuarios-service:8101/.well-known/jwks.json` |
| `OTEL_*` | Coletor de rastros | Sem exportação |
| `LOG_LEVEL` | Nível de log | `INFO` |

Endereço de integração: `https://portal-b2b-integracao-alb-846612406.us-east-2.elb.amazonaws.com`, rota `/api/v1/pedidos`. O certificado do endereço não é de uma autoridade pública, então o navegador mostra um aviso.

### 12.3 Execução local

Com o Docker aberto, na pasta `services/pedidos-service`:

```powershell
docker compose -f compose.demo.yml up -d --build gateway console
```

Sobe PostgreSQL 17 montado com o SQL do BDSD, Redpanda com os 14 tópicos, um emissor de token de teste, as duas réplicas, o gateway em `localhost:18107` e o Redpanda Console em `localhost:18091`. Para rodar o fluxo completo pelo gateway:

```powershell
docker compose -f compose.demo.yml run --build --rm teste
```

---

## 13. Testes e validação

### 13.1 Testes automatizados

| Arquivo | O que cobre | Funções |
|---|---|---|
| `test_aceitacao.py` | Os 39 critérios de aceitação, em memória, pelas portas | 51 |
| `test_contratos_produtores.py` | Exemplos e schemas iguais aos dos produtores e consumidores | 7 |
| `test_postgres_integracao.py` | Modelo do BDSD: venda, recusa, espera da oferta, vínculo da oferta com a negociação, prontidão, permissões, rollback da outbox, concorrência, peso, destino | 11 |
| `test_postgres_unidade.py` | Conversões do adaptador | 1 |
| `test_kafka_seguranca.py` | Configuração de TLS e SASL, sem expor senha | 4 |
| `test_regressoes_integracao.py` | Texto inválido na fila de erros, reconciliador com muitas pendências, limites da fila de erros | 5 |
| `test_fluxo_real.py` | Fluxo da seção 7.4 com Redpanda, duas réplicas e gateway, mais fila de erros, métricas e prontidão | 1 |
| `test_integracao_ux.py` | Cliente HTTP das telas de UX | 3 |

Com os casos parametrizados, são **129 testes**, mais **46 testes Node** do cliente de UX, todos aprovados no deploy do commit `7dfc1ea`. A suíte roda dentro do pipeline: sem ela verde, nada vai para a AWS.

### 13.2 Avaliação do grupo de Teste e Qualidade

A dupla de QA avaliou o serviço em 30/11/2026. Encontrou um defeito (E-01: exemplos de evento de Pedidos rejeitados pelos schemas do Mercado), corrigido no mesmo dia (`e20c75b`) e confirmado no reteste. Resultado: **aprovado, com os 39 critérios atendidos**. O relatório da dupla está no repositório `AmandaBfa/AED---Processo-e-Artefato-SD-`.

### 13.3 Testes no ambiente da AWS (07/12/2026, só leitura)

| Teste | Esperado | Obtido |
|---|---|---|
| `GET /health` na borda | 200 | 200 |
| `GET /.well-known/jwks.json` | Chaves RS256 | 200 |
| Lista sem token | 401 | 401 `TOKEN_INVALIDO`, em `application/problem+json` |
| Token inválido e token `alg: none` | 401 | 401 `TOKEN_INVALIDO` |
| Detalhe, histórico e destino sem token | 401 | 401 |
| `X-Correlation-Id` enviado | Devolvido | Devolvido |
| 20 chamadas seguidas | Estável | 20 × 401; média 0,57 s; máximo 0,78 s |
| Depois do deploy de `9d38d52` | 401 sem token | 401 |
| Depois do deploy de `7dfc1ea` | `/health` 200; lista sem token 401 | 200; 401 |

Não foi possível testar na AWS o fluxo autenticado nem um pedido completo: dependem de empresas e ofertas gravadas no banco por outros serviços (seção 17). `/health/ready` e `/metrics` não são expostos na borda.

### 13.4 Requisitos não funcionais

| RNF | Requisito | Situação |
|---|---|---|
| RNF-01 | Aritmética exata com `Decimal` | Atendido (testes de aceitação) |
| RNF-02 | Formato único de erro | Atendido (testes de aceitação) |
| RNF-03 | Ordem e contrato dos eventos publicados | Atendido (aceitação, contratos e schemas) |
| RNF-04 | Regras sem dependência de infraestrutura | Atendido (portas e dublês) |
| RNF-05 | Isolamento no banco | Atendido (teste de permissões no PostgreSQL) |
| RNF-06 | Latência com carga (p95 ≤ 500 ms na leitura) | **Não executado** |
| RNF-07 | Sem pedido duplicado com duas réplicas | Atendido (unicidade, trava por negociação e teste de concorrência) |
| RNF-08 | Publicação durável | Rollback da outbox testado no PostgreSQL; recuperação com broker parado **não repetida nesta versão** |
| RNF-09 | Prontidão com banco ou broker parado | Validado na v1.1 (12/11); **não repetido nesta versão** |
| RNF-10 | Sigilo entre empresas | Atendido (aceitação) e conferido na AWS sem token |
| RNF-11 | Correlação de ponta a ponta | Atendido (aceitação e fluxo completo) |

### 13.5 Demonstração sem os parceiros

Seguindo a PROF-05, o serviço tem dois roteiros locais que publicam os eventos dos parceiros no formato combinado: `apresentar` (o ciclo do pedido em 9 etapas) e `simular` (menu com cada evento, quem vê o quê, fila de erros e queda de uma réplica). Depois da adaptação ao banco do BDSD, os roteiros precisam gravar a negociação e as ofertas no `public` antes dos eventos, o que ainda não fazem (seção 15). O comando `teste` da seção 12.3 já faz isso.

---

## 14. Registro de decisões (ADRs)

Formato de cada decisão: contexto, decisão, alternativas, consequências, evidência no código e situação.

### Índice

| ADR | Decisão | Situação |
|---|---|---|
| 001 | Um serviço dono do ciclo de vida do pedido | Aceita |
| 002 | Integração só por eventos | Aceita |
| 003 | Pedido temporário na abertura da negociação | Confirmada pelo professor |
| 004 | Um pedido por oferta | Aceita; confirmação pendente com o professor |
| 005 | Venda concluída no fechamento | Confirmada pelo professor |
| 006 | Fechamento validado inteiro | Aceita |
| 007 | Destino informado pelo comprador depois da venda | Confirmada pela Logística |
| 008 | Única escrita HTTP é o destino | Aceita |
| 009 | Frete indisponível não cancela, sem limite de rodadas | Confirmada pela Logística |
| 010 | Cópia local de produto e oferta, com pendências e reconciliador | Aceita |
| 011 | Outbox transacional | Aceita |
| 012 | Consumo idempotente | Aceita |
| 013 | Retentativas e fila de erros `pedidos.dlt` | Aceita |
| 014 | `pedidoId` como chave de partição | Aceita |
| 015 | Token RS256 validado localmente | Confirmada pelo Identity |
| 016 | Visibilidade por empresa, com 404 | Aceita |
| 017 | Idempotência no `PUT /destino` | Aceita |
| 018 | Portas e adaptadores, com especificação ERS-LLM | Aceita |
| 019 | Python e FastAPI, com validação própria | Aceita |
| 020 | Limites de cidade e peso iguais aos dos produtores | Aceita |
| 021 | Modelo de banco do grupo de Banco de Dados | Aceita |
| 022 | Destino gravado em `public.endereco` | Aceita |
| 023 | Serialização por negociação | Aceita |
| 024 | Observabilidade com OpenTelemetry e X-Ray | Aceita |
| 025 | Deploy com Trivy e atualização de uma instância por vez | Aceita |
| 026 | Kafka com TLS e usuário e senha | Aceita |
| 027 | Oferta da negociação achada pelo vínculo da migration 008 | Aceita |

### ADR-001: Um serviço dono do ciclo de vida do pedido

- **Contexto:** o diagrama do professor tem um bloco "Pedidos" entre a negociação e a logística. Reserva, venda e entrega tocam o mesmo pedido.
- **Decisão:** um único serviço é dono do pedido, do nascimento à entrega. Os outros pedem mudanças por evento.
- **Alternativas:** espalhar o estado do pedido entre Negociação, Fornecimento e Logística.
- **Consequências:** uma fonte de verdade para o status e o histórico. Pedidos depende de muitos tópicos (11 consumidos).
- **Evidência:** `app/servico.py`, `app/dominio.py`.
- **Situação:** Aceita.

### ADR-002: Integração só por eventos

- **Contexto:** o kit da turma usa Kafka e proíbe chamadas síncronas entre APIs nos fluxos de negócio.
- **Decisão:** toda conversa de negócio é por evento. A única chamada síncrona é a busca das chaves públicas do Identity.
- **Alternativas:** perguntar por HTTP ao Fornecimento e à Negociação.
- **Consequências:** o serviço funciona com um parceiro fora do ar e se recupera sozinho. A consistência é eventual, e os eventos podem chegar fora de ordem (tratado nas ADRs 010 e 012).
- **Evidência:** `app/adaptadores/kafka.py`; não há cliente HTTP de negócio no código.
- **Situação:** Aceita.

### ADR-003: Pedido temporário na abertura da negociação

- **Contexto:** o professor definiu que o estoque é bloqueado por um pedido temporário, ainda sem comprador, quando o leilão abre (PROF-01). Na v1.1 o pedido só nascia no fechamento.
- **Decisão:** consumir `pedido_temporario_solicitado` da Negociação e criar um pedido `CRIADO` sem comprador. O `pedido_criado` dele é o que faz o Fornecimento reservar.
- **Alternativas:** criar o pedido só no fechamento (v1.1); reservar por evento do Mercado.
- **Consequências:** os lances só começam com a reserva confirmada. Há pedidos que nascem para ser cancelados, e o comprador não os vê.
- **Evidência:** handler de `pedido_temporario_solicitado` em `app/servico.py`; tabela `pedidos.pedido_temporario`. Decisão D-01 da ESP.
- **Situação:** Confirmada pelo professor.

### ADR-004: Um pedido por oferta

- **Contexto:** no leilão conjunto, várias ofertas de fornecedores diferentes formam um lote (PROF-03). Na reunião de 26/11 o professor pediu suporte a leilão com vários fornecedores.
- **Decisão:** um pedido por oferta, agrupados pelo `negociacaoId`.
- **Alternativas:** um pedido com vários itens e vários fornecedores.
- **Consequências:** reserva, venda, frete e entrega independentes por fornecedor, cada um com a sua origem. O comprador vê vários pedidos da mesma negociação.
- **Evidência:** unicidade `(negociacao_id, fornecimento_id)` em `pedidos.pedido_temporario`; filtro `negociacaoId` na lista.
- **Situação:** Aceita; falta o professor confirmar que "um pedido por fornecedor" atende.

### ADR-005: Venda concluída no fechamento

- **Contexto:** a Logística propôs concluir a venda na entrega. O professor definiu que a venda conclui no fechamento (PROF-02).
- **Decisão:** `VENDA_CONCLUIDA` no fechamento com vencedor, com os valores da alocação, sem recálculo.
- **Alternativas:** concluir na entrega.
- **Consequências:** problemas de frete não desfazem a venda (ADR-009). O Fornecimento dá baixa no estoque ao receber a venda.
- **Evidência:** handler de `negociacao_fechada`; decisão D-06.
- **Situação:** Confirmada pelo professor.

### ADR-006: Fechamento validado inteiro

- **Contexto:** um fechamento pode chegar com uma alocação que não bate com o pedido (outra quantidade, reserva não confirmada).
- **Decisão:** validar todas as alocações antes de mudar qualquer pedido. Se uma falhar, nada muda, a mensagem vai para a fila de erros e a negociação continua aberta em Pedidos até chegar um fechamento correto.
- **Alternativas:** aplicar as alocações válidas e descartar as outras.
- **Consequências:** nunca há venda pela metade. Um fechamento errado precisa ser corrigido pela Negociação.
- **Evidência:** validação do fechamento em `app/dominio.py`; critério de fechamento incompatível na suíte de aceitação. Decisão D-07.
- **Situação:** Aceita.

### ADR-007: Destino informado pelo comprador depois da venda

- **Contexto:** a Negociação não envia destino, e o leilão não está ligado a uma demanda. A Logística precisa do destino para cotar.
- **Decisão:** o comprador informa cidade, UF e data desejada pelo `PUT /destino`. A Logística cota a partir do `pedido_atualizado` em `AGUARDANDO_FRETE`.
- **Alternativas:** destino da demanda indicada no lance; endereço cadastrado da empresa.
- **Consequências:** um passo manual entre a venda e o frete. Não há prazo para o comprador informar (pergunta ao professor).
- **Evidência:** rota `PUT /api/v1/pedidos/{id}/destino` em `app/http.py`. Decisões D-02 e D-03, esta confirmada pela Logística na ESP-LOG-001 v1.4.
- **Situação:** Confirmada pela Logística.

### ADR-008: Única escrita HTTP é o destino

- **Contexto:** quem muda o pedido são os eventos dos parceiros.
- **Decisão:** sem `POST` de criação e sem `PATCH` de status.
- **Alternativas:** API de escrita completa.
- **Consequências:** o estado sempre segue o fluxo combinado; ninguém pula etapa pela API. A demonstração sem os parceiros precisa de eventos de teste (PROF-05).
- **Evidência:** `app/http.py` só tem a rota de escrita do destino. Decisão D-04.
- **Situação:** Aceita.

### ADR-009: Frete indisponível não cancela, sem limite de rodadas

- **Contexto:** quando nenhuma transportadora aceita, o estoque já foi baixado e não há estorno na v1.
- **Decisão:** registrar a ocorrência sem mudar o status nem a versão. A Logística abre nova solicitação, e não há limite de rodadas.
- **Alternativas:** cancelar o pedido; limitar as rodadas.
- **Consequências:** a venda nunca se perde por frete. Um pedido pode ficar muito tempo aguardando.
- **Evidência:** handler de `frete_indisponivel`. Decisões D-05 e D-12, confirmadas pela Logística (ESP-LOG-001 v1.4, issue ArrozbR/portal-b2b-logistica-transporte#1).
- **Situação:** Confirmada pela Logística.

### ADR-010: Cópia local de produto e oferta, com pendências e reconciliador

- **Contexto:** o pedido precisa de nome, unidade, peso e origem, que são de outros serviços. Os eventos podem chegar fora de ordem: a solicitação antes do produto, por exemplo.
- **Decisão:** guardar cópia de produto e oferta. Se faltar algo, a solicitação fica pendente e é reavaliada quando o dado chega e por um reconciliador a cada 60 s. Depois da adaptação ao BDSD, a fonte principal passou a ser a leitura do `public`, e o evento só completa o que falta.
- **Alternativas:** perguntar por HTTP no momento da criação; mandar a solicitação para a fila de erros.
- **Consequências:** nenhuma solicitação se perde por ordem de chegada. O pedido guarda um retrato do produto: mudar o catálogo não muda pedidos já criados.
- **Evidência:** handlers de produto e oferta, `reconciliar` em `app/main.py`; teste `test_solicitacao_espera_a_oferta_chegar_ao_public`.
- **Situação:** Aceita.

### ADR-011: Outbox transacional

- **Contexto:** gravar no banco e publicar no Kafka não é atômico. Se o serviço cair entre os dois, o evento se perde ou sai sem a mudança.
- **Decisão:** a mensagem é gravada em `pedidos.outbox` na mesma transação da mudança. Um publicador separado envia com `acks=all` e idempotência no produtor, e marca como enviada.
- **Alternativas:** publicar logo depois do commit.
- **Consequências:** nenhum evento se perde com o broker fora; a entrega é "pelo menos uma vez", então os consumidores deduplicam pelo `eventId`.
- **Evidência:** `app/adaptadores/kafka.py` (publicador com `FOR UPDATE SKIP LOCKED` e espera crescente); teste `test_falha_na_outbox_desfaz_a_venda`.
- **Situação:** Aceita.

### ADR-012: Consumo idempotente

- **Contexto:** o Kafka pode reentregar mensagens, e um parceiro pode reenviar o mesmo fato com outro `eventId`.
- **Decisão:** registrar `(source, eventId)` em `pedidos.processed_events` na transação do efeito e reconhecer repetição de negócio pelos campos de cada tópico. O offset só é confirmado depois.
- **Alternativas:** confiar só no `eventId`; confirmação automática do offset.
- **Consequências:** a mesma solicitação enviada 6 vezes gera um pedido; duas recusas iguais geram um cancelamento.
- **Evidência:** registro de evento processado no repositório; `enable_auto_commit=False` e confirmação manual em `app/adaptadores/kafka.py`. RN-27.
- **Situação:** Aceita.

### ADR-013: Retentativas e fila de erros `pedidos.dlt`

- **Contexto:** uma mensagem com problema não pode travar a partição, e não pode sumir sem rastro.
- **Decisão:** mensagem inválida vai direto para `pedidos.dlt`. Erro inesperado tem 3 tentativas (espera de 1 s e 2 s) e depois vai para a fila de erros. Banco fora não conta como falha da mensagem: ela é reentregue. A mensagem na fila tem o original (até 64 KiB, sem segredos), o código e a tentativa.
- **Alternativas:** descartar; tentar para sempre.
- **Consequências:** o consumo segue, e o QA e a operação veem o que foi rejeitado.
- **Evidência:** `app/adaptadores/kafka.py` (limite de 64 KiB e remoção de segredos); testes de regressão da fila de erros.
- **Situação:** Aceita.

### ADR-014: `pedidoId` como chave de partição

- **Contexto:** os consumidores precisam receber as versões de um pedido na ordem.
- **Decisão:** a chave Kafka dos eventos publicados é o `pedidoId`, igual ao `aggregateId`. A outbox só envia a versão seguinte depois da anterior.
- **Alternativas:** chave pela negociação.
- **Consequências:** ordem garantida por pedido; pedidos diferentes andam em paralelo.
- **Evidência:** montagem do envelope em `app/contratos.py`; consulta da outbox ordenada por criação e versão.
- **Situação:** Aceita.

### ADR-015: Token RS256 validado localmente

- **Contexto:** chamar o Identity a cada requisição criaria dependência síncrona e latência.
- **Decisão:** validar o JWT RS256 com a chave pública do JWKS, em cache. Emissor, audiência, claims e formato de erro foram combinados com o Identity.
- **Alternativas:** consultar o Identity a cada requisição.
- **Consequências:** o serviço autentica mesmo com o Identity lento. Um token revogado continua aceito até expirar.
- **Evidência:** `app/http.py` e `app/adaptadores/jwks.py`. Decisão D-11, confirmada na issue Matheus-Allvz/Identity-Service#27.
- **Situação:** Confirmada pelo Identity.

### ADR-016: Visibilidade por empresa, com 404

- **Contexto:** comprador e fornecedor não podem ver pedidos de outras empresas, nem saber que existem.
- **Decisão:** filtrar por empresa e perfil antes da paginação; pedido invisível responde 404, não 403.
- **Alternativas:** responder 403 para pedido de outra empresa.
- **Consequências:** não vaza a existência de pedidos; os totais da lista já vêm filtrados.
- **Evidência:** consultas da lista e do detalhe no repositório; CA-31 e RNF-10.
- **Situação:** Aceita.

### ADR-017: Idempotência no `PUT /destino`

- **Contexto:** a tela pode reenviar o destino se a rede falhar.
- **Decisão:** `Idempotency-Key` opcional, com escopo por usuário, empresa, perfil e rota; resposta 2xx memorizada por 24 h na mesma transação da mudança.
- **Alternativas:** depender só da regra de repetição do destino.
- **Consequências:** reenvio seguro sem versão nova; chave reaproveitada com outro corpo responde 409.
- **Evidência:** `pedidos.idempotency_keys`; RN-24, CA-23.
- **Situação:** Aceita.

### ADR-018: Portas e adaptadores, com especificação ERS-LLM

- **Contexto:** o grupo de Teste e Qualidade definiu o modelo ERS-LLM v1.2 para as especificações, com portas para o código ser testado sem infraestrutura.
- **Decisão:** a ESP-PED-001 define 4 portas e o ponto de entrada `create_app`. Os 39 critérios rodam em memória; o comportamento de banco e broker real virou requisito não funcional, testado com PostgreSQL e Redpanda.
- **Alternativas:** testes só de ponta a ponta.
- **Consequências:** suíte de aceitação rápida e independente; a troca do banco (ADR-021) não mexeu nas regras.
- **Evidência:** `app/portas.py`, `tests/dubles.py`, `tests/test_aceitacao.py`. Decisão D-09.
- **Situação:** Aceita.

### ADR-019: Python e FastAPI, com validação própria

- **Contexto:** o grupo usa Python nos três serviços. A ordem dos erros exige autenticar antes de validar o corpo.
- **Decisão:** FastAPI, mas lendo corpo e parâmetros no próprio serviço, depois do token, do contexto e do perfil.
- **Alternativas:** validação automática do FastAPI (responderia 422 antes do 401).
- **Consequências:** a ordem de erros da especificação é respeitada; mais código de validação em `app/contratos.py`.
- **Evidência:** `app/http.py`, `app/contratos.py`.
- **Situação:** Aceita.

### ADR-020: Limites de cidade e peso iguais aos dos produtores

- **Contexto:** com limites menores que os do Fornecimento e do Produtos, uma oferta válida lá ia para a fila de erros aqui.
- **Decisão:** cidade com 1 a 255 caracteres e peso unitário até 999999999,999 kg.
- **Alternativas:** manter limites próprios.
- **Consequências:** nenhuma mensagem válida no produtor é rejeitada aqui por tamanho.
- **Evidência:** `app/contratos.py`. Decisão D-10, issue #9 do repositório do grupo.
- **Situação:** Aceita.

### ADR-021: Modelo de banco do grupo de Banco de Dados

- **Contexto:** em 06/12 a AWS foi recriada e o banco passou a ter só o modelo do grupo de Banco (`zzMaverick/BDSD`), que só muda por migration publicada lá. O serviço subia, mas não ficava pronto.
- **Decisão:** gravar no modelo deles: pedido temporário em `pedidos.pedido_temporario`, venda em `public.pedido` com o mesmo id, histórico em `pedidos.pedido_historico`, dados sem coluna no modelo em registros de `pedidos.audit_log`. Sem migration própria. IDs principais em UUID e quantidade inteira (ESP v2.4).
- **Alternativas:** manter schema próprio (proposta em zzMaverick/BDSD#14, que o grupo de Banco pediu para remodelar).
- **Consequências:** um modelo só para a turma. Empresa, produto, negociação e oferta precisam existir no banco antes dos eventos; evento com ID fora de UUID vai para a fila de erros.
- **Evidência:** `app/adaptadores/postgres.py`; `migracoes/bdsd/`; testes de `test_postgres_integracao.py` sobre o SQL do BDSD. Migrations `005`, `009` e `012`, aplicadas no RDS em 07/12.
- **Situação:** Aceita.

### ADR-022: Destino gravado em `public.endereco`

- **Contexto:** `public.pedido` só guarda o id de um endereço, e o comprador informa cidade e UF. O grupo de Banco orientou gravar o endereço (issue #55 do repositório do grupo).
- **Decisão:** reaproveitar um endereço do comprador com a mesma cidade e UF ou gravar um novo, do tipo `ENTREGA`, e ligar ao pedido.
- **Alternativas:** ligar só a endereço já existente (versão anterior); guardar o destino só na auditoria.
- **Consequências:** o destino fica no modelo oficial e pode ser lido por outros serviços. A coluna `cidade` tem 100 caracteres; o nome completo fica na auditoria.
- **Evidência:** atualização do pedido em `app/adaptadores/postgres.py`; teste `test_destino_sem_endereco_cadastrado_e_gravado_no_public`. Commit `9d38d52`.
- **Situação:** Aceita.

### ADR-023: Serialização por negociação

- **Contexto:** com duas réplicas, uma solicitação atrasada pode chegar junto com o fechamento da mesma negociação.
- **Decisão:** trava transacional por negociação (`pg_advisory_xact_lock`) na criação e no fechamento.
- **Alternativas:** confiar na ordem do Kafka (os tópicos são diferentes, então não há ordem entre eles).
- **Consequências:** nunca sobra pedido `CRIADO` de negociação encerrada. Mensagens da mesma negociação esperam umas às outras.
- **Evidência:** trava por negociação em `app/adaptadores/postgres.py`; teste de transações serializadas. RN-13, RNF-07.
- **Situação:** Aceita.

### ADR-024: Observabilidade com OpenTelemetry e X-Ray

- **Contexto:** a Infraestrutura padronizou logs, métricas e rastreamento para todos os serviços na AWS.
- **Decisão:** logs JSON com `correlationId`, métricas no padrão da Infra mais as do domínio, rastros OpenTelemetry com IDs do X-Ray e `traceparent` nas mensagens e na outbox.
- **Alternativas:** só logs.
- **Consequências:** dá para seguir uma requisição pelo portal, pelos eventos e pelos outros serviços. Sem coletor configurado (local), só a exportação fica desligada.
- **Evidência:** `app/adaptadores/telemetria.py`, `app/main.py`, `app/servico.py`. Commit `8b21047`.
- **Situação:** Aceita.

### ADR-025: Deploy com Trivy e atualização de uma instância por vez

- **Contexto:** a Infraestrutura exigiu zero vulnerabilidade crítica nas imagens e atualização sem derrubar o serviço.
- **Decisão:** seguir o modelo de workflow da Infra, mantendo a suíte completa antes da AWS, com tag imutável, Trivy e atualização da app1 antes da app2.
- **Alternativas:** deploy das duas instâncias ao mesmo tempo.
- **Consequências:** imagem com vulnerabilidade ou falha na app1 não chega à app2; o serviço continua no ar durante o deploy.
- **Evidência:** `.github/workflows/deploy-pedidos.yml`.
- **Situação:** Aceita.

### ADR-026: Kafka com TLS e usuário e senha

- **Contexto:** a Infraestrutura preparou o cluster seguro (RNF-20 do kit). Sem suporte, o serviço perderia a conexão quando ele fosse ligado.
- **Decisão:** ler protocolo, mecanismo, usuário, senha e certificado das variáveis do Compose da Infra e usá-los no produtor e no consumidor. Configuração inválida interrompe a subida sem mostrar a senha.
- **Alternativas:** esperar a Infra ligar o cluster para adaptar.
- **Consequências:** o serviço funciona com o cluster seguro ou sem ele, só pela configuração.
- **Evidência:** `app/adaptadores/kafka.py`; `tests/test_kafka_seguranca.py`; issue #53. Commit `614a659`.
- **Situação:** Aceita.

### ADR-027: Oferta da negociação achada pelo vínculo da migration 008

- **Contexto:** em 07/12 a Negociação passou a gravar cada oferta da negociação em `public.fornecimento`, com id gerado pelo banco (D59 da ESP-NEG-001), porque a mesma oferta pode estar em várias negociações. Os eventos continuam com o id da oferta. O Pedidos procurava a linha por esse id e não a achava.
- **Decisão:** achar a linha pelo vínculo `fornecimentos.fornecimento_oferta` da migration 008 do BDSD (`oferta_id` e `negociacao_id`), que o `svc_pedidos` já pode ler, e gravar o id da linha em `pedidos.pedido_temporario.fornecimento_id`. O pedido, a API e os eventos continuam com o `fornecimentoId` do evento. Sem vínculo, vale a linha cujo id é o próprio `fornecimentoId`, e, se a 008 não estiver aplicada, só essa busca é feita.
- **Alternativas:** a Negociação gravar a linha com o id da oferta (não cabe no modelo, em que a oferta se repete entre negociações); procurar por negociação, fornecedor e produto (ambíguo se o mesmo fornecedor tiver duas ofertas no lote).
- **Consequências:** nenhuma mudança de contrato. O pedido só é criado quando a Negociação gravar o vínculo; até lá, a solicitação fica pendente e é reavaliada pelo reconciliador.
- **Evidência:** `_fornecimento_da_negociacao` em `app/adaptadores/postgres.py`; teste `test_oferta_gravada_pela_negociacao_e_achada_pelo_vinculo`. Commit `7dfc1ea`.
- **Situação:** Aceita.

---

## 15. Limitações conhecidas

| Item | Motivo | Efeito |
|---|---|---|
| Fluxo completo não roda na AWS | A sincronização do Identity para `public.empresa` ainda não está no ar, e ninguém grava o vínculo `fornecimentos.fornecimento_oferta` (seção 17) | Na AWS nenhum pedido é criado; a venda sem empresa vai para a fila de erros após 3 tentativas |
| Cidade cortada em 100 caracteres em `public.endereco` | Tamanho da coluna do modelo | O nome completo fica na auditoria e aparece na API |
| Sem prazo para informar o destino | Não definido pelo professor | Um pedido vendido pode ficar em `VENDA_CONCLUIDA` sem frete |
| Sem limite de rodadas de frete | Decisão com a Logística (ADR-009) | Um pedido pode ficar muito tempo aguardando frete |
| Token revogado aceito até expirar | Validação local (ADR-015) | Depois de logout ou bloqueio, o acesso continua até a expiração |
| Produtos em `UN`, `CX` e `L` sem peso unitário | O peso vem de `produtos.produto_detalhe` ou do evento de produto | A solicitação fica pendente até o peso existir |
| Sem nota fiscal, pagamento, cancelamento manual e estorno | Fora do portal na v1 | — |
| Teste de carga não executado | Faltou tempo depois da troca de banco | Sem medida de desempenho com muitos usuários |
| Roteiros `apresentar` e `simular` desatualizados | Não gravam negociação e ofertas no `public` | Param na etapa 2; a demonstração local usa o comando `teste` |
| Outbox, eventos processados e auditoria sem limpeza | Não implementada | As tabelas crescem com o uso |

---

## 16. Divergências entre o planejado e o implementado

| Planejado | Implementado | Motivo |
|---|---|---|
| v1.1: pedido criado depois do fechamento, venda concluída por `PATCH` | Pedido temporário na abertura e venda no fechamento, sem `PATCH` | Regras do professor (PROF-01 e PROF-02) |
| Schema próprio `pedidos` com tabelas e migration do serviço | Modelo do grupo de Banco, sem migration própria | Banco único definido para a turma |
| IDs externos como texto livre e quantidade decimal | UUID nos IDs principais e quantidade inteira | Tipos das colunas do banco |
| Destino só na auditoria, ligado a endereço existente | Destino gravado em `public.endereco` | Orientação do grupo de Banco |
| Lista sem nome do produto | `produtoNome` na lista (v2.3) | Pedido do grupo de UX |
| Validação operacional repetida a cada versão | Feita na v1.1; nesta versão, coberta pelos testes com PostgreSQL e Redpanda | Prazo; seção 13.4 |

---

## 17. Pendências com outros grupos

| Grupo | Pendência | Efeito | Onde |
|---|---|---|---|
| Autenticação | Pôr no ar a sincronização que copia os tenants para `public.empresa` (decidida em 07/12; o Banco já deu o acesso nas migrations 015 e 016) | Sem empresa, a venda não grava `public.pedido` | Matheus-Allvz/Identity-Service#40 |
| Negociação e Banco | Gravar o vínculo `fornecimentos.fornecimento_oferta` junto com a linha de `public.fornecimento` (hoje só o `svc_mercado` tem `INSERT` nele) | Sem o vínculo, o Pedidos não acha a oferta da negociação e o pedido temporário fica pendente | ADR-027; zzMaverick/BDSD#25 |
| UX | Ligar as telas oficiais de pedidos à API | O portal mostra pedidos de exemplo | Guia em `docs/pedidos/integracao/ux.md` |
| Infraestrutura | Certificado válido no endereço de integração | Aviso de segurança no navegador | — |
| QA | Reteste integrado com os serviços reais | A aprovação atual usa eventos simulados dos parceiros | — |
| Professor | Confirmar um pedido por fornecedor no leilão conjunto; prazo do destino; nota fiscal e cancelamento manual fora da v1 | Podem mudar regras | ESP-PED-001 §13 |

---

## 18. Referências

- ESP-PED-001 v2.4: [`docs/pedidos/requisitos.md`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/docs/pedidos/requisitos.md)
- Contratos de eventos: [`docs/pedidos/contratos/`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/tree/main/docs/pedidos/contratos)
- Guia de integração para UX: [`docs/pedidos/integracao/ux.md`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/docs/pedidos/integracao/ux.md)
- README do serviço: [`services/pedidos-service/README.md`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/services/pedidos-service/README.md)
- Especificações parceiras: ESP-NEG-001 (Negociação), ESP-MRC-001 (Mercado), ESP-FRN-001 e ESP-PRD-001 (Fornecimento e Produtos), ESP-LOG-001 (Logística)
- Modelo de banco: <https://github.com/zzMaverick/BDSD>
- Kit de infraestrutura: <https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra>
- RFC 7807 (Problem Details for HTTP APIs) e RFC 7519 (JSON Web Token)
- C. Richardson, padrões *Transactional Outbox* e *Saga*, microservices.io
- M. Nygard, *Documenting Architecture Decisions* (2011)

---

## Glossário

| Termo | Significado |
|---|---|
| Pedido temporário | Pedido sem comprador, criado na abertura da negociação para bloquear o estoque da oferta |
| Oferta (fornecimento) | Quantidade de um produto que um fornecedor coloca à venda, com preço e origem |
| Alocação | Parte do fechamento que diz qual pedido foi vendido, em que quantidade e por qual valor |
| Outbox | Tabela onde o evento é gravado junto com a mudança, para ser publicado depois |
| Fila de erros (DLT) | Tópico `pedidos.dlt`, para onde vão as mensagens que o serviço não conseguiu processar |
| Reconciliador | Rotina que, a cada 60 s, reavalia solicitações pendentes e entregas guardadas |
| BDSD | Repositório do grupo de Banco de Dados com o modelo único do banco |

---

## Histórico de revisões

| Versão da ESP | Data | Mudança |
|---|---|---|
| 1.1 | 12/11/2026 | Primeiro fluxo implementado: pedido no fechamento, conclusão por `PATCH` |
| 2.0 | 19/11/2026 | Pedido temporário, leilão conjunto, venda no fechamento, destino pelo comprador; decisões D-01 a D-08 |
| 2.1 | 19/11/2026 | Formato ERS-LLM v1.2: 10 RFs, 39 CAs, 29 RNs, 11 RNFs |
| 2.2 | 23/11/2026 | Respostas da Logística e do Identity; limites iguais aos dos produtores (D-10 a D-12) |
| 2.3 | 29/11/2026 | `produtoNome` na lista, a pedido do grupo de UX |
| 2.4 | 06/12/2026 | Modelo de banco do BDSD, IDs em UUID e quantidade inteira |

| Commit | Data | Mudança no código |
|---|---|---|
| `e61bd0e` | 26/11 | Implementação da ESP v2.2 |
| `17bb3d9` | 27/11 | Deploy na AWS |
| `0584a8f` | 29/11 | Nome do produto na lista |
| `e20c75b` | 30/11 | Correção do defeito E-01 do QA |
| `614a659` | 05/12 | Kafka seguro e contratos alinhados |
| `8b21047` | 06/12 | Observabilidade e deploy com Trivy |
| `0036f70` e `e316db3` | 06/12 | Modelo do BDSD e peso de `produto_detalhe` |
| `9d38d52` | 07/12 | Destino gravado em `public.endereco` |
| `7dfc1ea` | 07/12 | Oferta da negociação achada pelo vínculo da migration 008 |
