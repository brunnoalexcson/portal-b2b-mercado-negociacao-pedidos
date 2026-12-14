# Relatório Geral — Microsserviço de Mercado

**Grupo:** Mercado, Negociação e Pedidos  
**Sistema:** Portal B2B Distribuído (disciplina de Sistemas Distribuídos, 2026)  
**Serviço:** `mercado-service` (matching engine)  
**Responsável:** Brunno Alexcson  
**Especificação:** ESP-MRC-001 v0.23  
**Código:** commit `3ca1fff` da `main` (13/12); a última mudança no código do serviço é a `0c38e19` (duração do leilão em minutos, v0.23)  
**Data:** 07/12/2026 (versão final em 14/12/2026)  
**Repositório:** <https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos> (`services/mercado-service` e `docs/mercado`)

---

## Como ler este relatório

Este relatório reúne, num documento só, o que o microsserviço de Mercado faz, como foi construído, cada decisão tomada e como foi testado. Ele segue três regras:

1. **Toda decisão tem situação.** Aceita (vale e está implementada), Confirmada (aceita e confirmada pelo professor ou pelo grupo parceiro) ou Pendente (depende de resposta externa).
2. **Toda decisão aceita aponta onde está no código.** O campo "Evidência" traz o arquivo, a tabela ou o tópico.
3. **O que não foi feito está declarado.** A seção 15 lista as limitações, a seção 16 as divergências entre o planejado e o implementado, e a seção 13 diz o que não foi testado.

Os requisitos citados (RF, RN, RNF, CA) são os da [ESP-MRC-001](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/docs/mercado/requisitos.md), escrita no modelo ERS-LLM v1.2 do grupo de Teste e Qualidade. As decisões de projeto da ESP (DG-01 a DG-72) estão resumidas aqui como ADRs, com o número da DG de origem.

| Seção | Assunto |
|---|---|
| 1 e 2 | Objetivo, escopo, uso de IA e lugar do serviço no portal |
| 3 e 4 | Arquitetura e modelo de domínio |
| 5 a 7 | Requisitos, API REST e eventos |
| 8 a 11 | Segurança, persistência, falhas e observabilidade |
| 12 e 13 | Implantação, testes e validação |
| 14 | Registro de decisões (ADRs) |
| 15 a 17 | Limitações, divergências e pendências |

---

## 1. Introdução

### 1.1 Objetivo

O Mercado é o bloco 5 do diagrama do professor, o *matching engine*. Ele acompanha, por produto, a oferta disponível e a demanda aberta, e decide **como** cada compra vai ser negociada:

- quando a oferta dá conta da demanda, o comprador escolhe uma oferta na vitrine (ordenada pelo menor preço) e abre uma **negociação direta** (`VENDA_DIRETA`);
- quando a demanda supera a oferta, o Mercado **sugere um leilão** aos fornecedores do produto. Eles aceitam e formam um **lote**, e no fechamento do lote o Mercado publica o **leilão em lote** (`LEILAO_DIRETO`) com o preço inicial, o incremento mínimo e a participação de cada fornecedor.

Nos dois casos, quem conduz a negociação depois é a Negociação. O Mercado registra a formação original e, no fim, recebe o resultado para abater o saldo da demanda.

### 1.2 Escopo entregue

| Item | Requisito |
|---|---|
| Cópia local das ofertas (preço, origem e disponível), a partir dos eventos do Fornecimento | RF-01 |
| Cópia local dos produtos (nome e unidade), a partir dos eventos de Produtos | RF-02 |
| Demandas únicas e ocorrências de recorrentes, com saldo | RF-03 |
| Cancelamento de demandas, inclusive o que chega antes da criação | RF-04 |
| Balanço do produto (oferta total × demanda total e situação) | RF-05 |
| Sugestão de leilão quando a demanda excede a oferta | RF-06 |
| Vitrine pelo menor preço, com ofertas aptas para a demanda do comprador | RF-07 |
| Abertura de negociação direta pelo comprador, com compra imediata opcional | RF-08 |
| Formação do lote: aceitar, alterar e sair da sugestão | RF-09 |
| Fechamento do lote (T1) e publicação do leilão | RF-10 |
| Encerramento da negociação e abatimento do saldo pelo `negociacao_fechada` | RF-11 |
| Demandas com prazo vencido fora do balanço e das diretas | RF-12 |
| Consulta de negociações com visibilidade por empresa | RF-13 |
| Autenticação pelo token do Identity e autorização por perfil | RF-14 |
| Consumo seguro: validação, deduplicação, retentativas e fila de erros | RF-15 |
| Saúde, prontidão e métricas | RF-16 |
| Erros inesperados no formato único | RF-17 |

São 17 RFs, 35 regras de negócio (RN), 11 RNFs e 60 critérios de aceitação (CA-01 a CA-60), todos rastreados na matriz do §12 da ESP.

### 1.3 Fora do escopo

- **Fora do portal na v1 (nenhum serviço faz):** conversão entre unidades, compra conjunta entre compradores, lance em parte do lote, preço uniforme sugerido no lote, alerta de preço acima do mercado, notificação ativa (e-mail, push, WebSocket).
- **De outros serviços:**
  - conduzir a direta (propostas, contrapropostas, aceite, expiração) e o leilão (lances, vencedor, encerramento em T2, rateio do valor vencedor): Negociação;
  - pedido temporário, venda e destino da entrega: Pedidos;
  - reservar, liberar e baixar estoque, e alterar preço ou saldo da oferta: Fornecimento;
  - cadastrar produtos, ofertas e demandas, e declarar a demanda expirada: serviços de origem;
  - gravar a negociação e as ofertas da negociação no modelo do banco (`public.processo_negociacao` e `public.fornecimento`): Negociação (seção 14, ADR-025).
- **Decidido não fazer:** formar o par oferta × demanda automaticamente (quem escolhe é o comprador), cancelar negociação já definida, consumir `lance_realizado`, `produto_excluido` e eventos do Identity.

### 1.4 Uso de inteligência artificial

O Mercado foi desenvolvido com apoio do modelo **Claude Opus 5.5**, da Anthropic. A IA trabalhou a partir das decisões do responsável e das respostas do professor. O que ela produziu foi revisado pelo responsável e conferido pelos testes automatizados (seção 13.1) e pela avaliação do grupo de Teste e Qualidade (seção 13.2).

| Parte | Uso da IA | O que ficou com o responsável |
|---|---|---|
| Especificação (ESP-MRC-001) | Redação no modelo ERS-LLM v1.2: regras, critérios de aceitação em Gherkin, contratos dos eventos e exemplos, e conferência de coerência entre eles | Decisões de negócio (DG-01 a DG-72), interpretação das respostas do professor (PROF-01 a PROF-13) e alinhamento com Negociação e Pedidos |
| Código e testes | Implementação do `mercado-service` e dos testes a partir da especificação, e correções apontadas nas revisões | Revisão do código, execução dos testes e commits |
| Revisão e análise de issues | Leitura das issues e dos repositórios dos outros grupos (Teste e Qualidade, Banco de Dados, Infraestrutura e UX) e diagnóstico pela API na AWS | Decisão sobre o que é responsabilidade do Mercado e respostas nas issues |

---

## 2. Contexto

### 2.1 O Portal B2B

O portal liga compradores e fornecedores de produtos do agronegócio. Cada parte do fluxo é um microsserviço de um grupo da turma, e eles conversam por eventos num cluster Kafka (Redpanda). O banco é um PostgreSQL único (RDS na AWS), com o modelo mantido pelo grupo de Banco de Dados. O login é do serviço de Autenticação (Identity), que emite tokens JWT.

### 2.2 Papel do Mercado no fluxo

O Mercado cobre os passos 4 e 5 do fluxo principal.

| Passo | Quem age | O que acontece | Efeito no Mercado |
|---|---|---|---|
| 1 | Fornecimento e Produtos | Publicam produtos e ofertas | Guarda cópia local; recalcula o balanço |
| 2 e 3 | Compra e Demanda | Publica as demandas | Guarda a demanda com saldo; recalcula o balanço |
| 4 | **Mercado** | Calcula oferta × demanda por produto | Vitrine, aptidão, balanço; sugestão de leilão se a demanda exceder |
| 5 | **Mercado** | Define o modo de negociação | Direta pedida pelo comprador, ou lote fechado em T1 → `modo_negociacao_definido` (e `leilao_iniciado` no leilão) |
| 6 | Negociação | Pede os pedidos temporários, conduz propostas ou lances | — |
| 7 a 10 | Pedidos, Fornecimento, Logística | Pedido, reserva, venda e entrega | — |
| Fim do 6 | Negociação | Fecha a negociação | Recebe `negociacao_fechada`; abate o saldo da demanda |

### 2.3 Regras definidas pelo professor

| ID | Regra | Onde entra |
|---|---|---|
| PROF-01 | Oferta ≥ demanda: negociação direta para todos. Demanda > oferta: o sistema sugere ao fornecedor criar um leilão | ADR-005 e ADR-006 |
| PROF-02 | Ofertas de vários fornecedores do mesmo produto podem ser reunidas num único leilão | ADR-006 |
| PROF-03 | Ao criar o leilão (e ao abrir a direta), o estoque é bloqueado por um pedido temporário sem comprador | ADR-012 (executado por Negociação e Pedidos) |
| PROF-04 | O valor é dividido proporcionalmente entre os fornecedores; o lance inicial é a soma ponderada | ADR-009 e ADR-010 |
| PROF-05 | O comprador dá lance no lote inteiro; quem precisa de parte usa a direta | ADR-009 |
| PROF-06 | "Leilão reverso" é só mostrar o menor preço quando a oferta supera a demanda; não é evento programado | ADR-004 |
| PROF-08 | O mesmo fornecedor não tem duas ofertas do mesmo produto; desconto por volume é negociação direta | RN-14 |
| PROF-09 | Oferta com preço ou quantidade zero não é exibida | RN-04 |
| PROF-11 | Demanda sem fornecedor no portal é válida e serve para atrair fornecedores | RN-06 |
| PROF-12 | O estoque é por fornecimento (produto × fornecedor) | Chave `fornecimentoId` |
| PROF-13 | (27/11) A duração do leilão pode ser padrão, como 24 h, ou escolhida pelo fornecedor | ADR-008 |

---

## 3. Arquitetura

### 3.1 Visão geral

```text
                        +------------------------------------------------+
 Produtos     ------->  |                                                |
 Fornecimento ------->  |   mercado-service  (app1 e app2)               | ----> modo_negociacao_definido
 Demanda      ------->  |   consumidor Kafka -> regras -> repositório    | ----> leilao_iniciado
 Negociação   ------->  |   API REST         -> regras -> repositório    | ----> mercado.dlt
                        |   publicador da outbox, agendador de prazos (1 s)|
 Portal -> ALB/gateway -> /api/v1/mercado  (JWT do Identity)             |
 Identity     --JWKS->  |                                                |
                        +-----------------------+------------------------+
                                                |
                              PostgreSQL 17 (RDS), schema mercado
                          (BDSD 011 na AWS; Alembic 0001–0003 no local)
```

Duas réplicas iguais rodam atrás do balanceador. Elas não guardam estado em memória: tudo passa pelo banco. As travas por produto serializam as mudanças entre as réplicas, e o Kafka distribui as partições entre os consumidores do mesmo grupo (`mercado-service-v1`).

### 3.2 Responsabilidades

| Mercado faz | Mercado não faz |
|---|---|
| Calcula o balanço de cada produto e sugere leilão | Não conduz propostas, lances nem encerramento |
| Valida e define a negociação direta pedida pelo comprador | Não forma pares oferta × demanda sozinho |
| Forma o lote e calcula preço inicial, incremento e participação | Não rateia o valor vencedor (só publica a participação) |
| Publica a decisão com o mesmo `negociacaoId` usado depois por todos | Não cria pedido nem mexe em estoque |
| Abate o saldo da demanda no fechamento | Não declara a demanda expirada (regra do Demanda) |
| Mantém sigilo entre empresas nas consultas | Não autentica usuário (só valida o token) |

A única chamada síncrona a outro serviço é a busca das chaves públicas (JWKS) no Identity, com cache.

### 3.3 Stack

| Camada | Escolha |
|---|---|
| Linguagem e API | Python 3.12, FastAPI, Uvicorn |
| Banco | PostgreSQL 17 (psycopg 3 com pool); migrações locais com Alembic |
| Mensageria | Kafka/Redpanda com aiokafka; `SASL_SSL` (SCRAM-SHA-256) na AWS |
| Autenticação | PyJWT, RS256, chaves do JWKS do Identity |
| Observabilidade | OpenTelemetry (OTLP), Prometheus (`/metrics`), logs com `correlationId` |
| Contêiner | Imagem `python:3.12-slim`, usuário não root `65532`, varredura do Trivy no CI |
| Testes | pytest; PostgreSQL real e Redpanda no `compose.demo.yml` |

### 3.4 Organização do código

Portas e adaptadores: as regras não importam banco, Kafka nem HTTP (RNF-04).

| Arquivo | Papel |
|---|---|
| `app/dominio.py` | Regras puras e casos de uso: aptidão, balanço, sugestão, lote, participação, consumo de eventos, prazos |
| `app/portas.py` | Contratos das portas (repositório, barramento, relógio, chaves) e a configuração |
| `app/contratos.py` | Validação dos eventos consumidos e montagem dos publicados |
| `app/http.py` | Rotas, autenticação, ordem de erros, RFC 7807, idempotência e métricas |
| `app/adaptadores/postgres.py` | Repositório no schema `mercado`, travas e outbox |
| `app/adaptadores/kafka.py` | Consumidor, publicador da outbox e DLT |
| `app/adaptadores/jwks.py` | Chaves públicas do Identity com cache |
| `app/adaptadores/bdsd.py` | Leitura opcional do `public` do BDSD (desligada na AWS, ADR-024) |
| `app/adaptadores/telemetria.py` | OpenTelemetry e `traceparent` nos cabeçalhos Kafka |
| `app/main.py` | Monta a aplicação, o consumidor, o publicador e o agendador de prazos |
| `migracoes/` | Alembic 0001 a 0003 (uso local e na demonstração) |

---

## 4. Modelo de domínio

### 4.1 Entidades

| Entidade | O que guarda | Tabela |
|---|---|---|
| Produto | Nome e unidade (régua do balanço) | `mercado.produto` |
| Oferta | Fornecedor, produto, preço, origem, disponível e os instantes de cada atualização | `mercado.oferta` |
| Demanda | Comprador, produto, quantidade, saldo, em negociação, preço máximo, destino, prazo e situação | `mercado.demanda` |
| Sugestão de leilão | Situação, janela de adesão, duração escolhida e balanço que a gerou | `mercado.sugestao_leilao` |
| Aceite | Oferta, fornecedor e quantidade no lote, na ordem de aceite | `mercado.aceite_leilao` |
| Negociação | Modo, situação, valores, compra imediata e itens da formação original | `mercado.negociacao`, `mercado.negociacao_item` |

### 4.2 Estados e transições

**Demanda:** `AGUARDANDO` → `ATENDIDA` (saldo zerado pelo `negociacao_fechada`) ou `CANCELADA` (`demanda_cancelada`).

**Sugestão de leilão:**

```text
          gatilho verdadeiro
 (nada) ─────────────────────► ABERTA ──(gatilho falso)──► ENCERRADA
                                  │  ▲
                   1º aceite      │  │ saiu o último aceite e o gatilho continua verdadeiro
                                  ▼  │
                             EM_FORMACAO ──(saiu o último e o gatilho ficou falso)──► ENCERRADA
                                  │
                        fechamento do lote (T1), com itens
                                  ▼
                              CONVERTIDA  → vira negociação LEILAO_DIRETO
```

**Negociação:** `ABERTA` → `CONCLUIDA` (`negociacao_fechada` com `ENCERRADO`) ou `SEM_ACORDO` (`DESERTO`, `RECUSADO` ou `EXPIRADO`).

### 4.3 Regras de negócio principais

| Regra | Resumo | Código |
|---|---|---|
| Disponível livre (RN-04) | Disponível da oferta menos o que está em lote em formação; oferta com preço ou quantidade zero não é negociável | `disponivel_livre`, `dominio.py:64` |
| Saldo negociável (RN-15, DG-60) | `max(0, saldo − em negociação)` | `saldo_negociavel`, `dominio.py:68` |
| Balanço (RN-06) | `SEM_DEMANDA`, `SEM_OFERTA`, `OFERTA_SUFICIENTE` ou `DEMANDA_EXCEDENTE`, com o instante da mudança | `situacao_balanco`, `dominio.py:87` |
| Gatilho da sugestão (RN-16, DG-01) | Oferta > 0 e demanda > oferta × (1 + excesso mínimo %); padrão 0% | `gatilho_sugestao`, `dominio.py:97` |
| Oferta apta (RN-07) | Mesmo produto, negociável, preço ≤ máximo, fornecedor ≠ comprador, demanda aberta e no prazo | `oferta_apta`, `dominio.py:102` |
| Vitrine (RN-11) | Menor preço; empate pelo maior disponível e depois a oferta mais antiga | `chave_vitrine`, `dominio.py:109` |
| Abertura da direta (RN-14, RN-15) | Validações em ordem; quantidade ≤ saldo negociável e ≤ disponível livre | `abrir_direta`, `dominio.py:860` |
| Aceite (RN-17 a RN-19) | Primeiro aceite abre a janela; quantidade separada do disponível livre; alterar e sair até T1 | `aceitar`, `dominio.py:930` |
| Fechamento do lote (RN-21) | Janela vencida, todos os elegíveis no lote ou gatilho falso | `_fechar_lote`, `dominio.py:300` |
| Preço inicial e incremento (RN-22) | Soma de quantidade × preço; incremento = max(0,01; 1% do preço inicial) | `montar_lote`, `incremento_minimo`, `dominio.py:143` e `:114` |
| Participação (RN-23) | `valorItem / precoInicial`, 4 casas, maior resto (soma exata 1,0000) | `participacoes`, `dominio.py:120` |
| Fechamento (RN-25 a RN-27) | Primeiro `negociacao_fechada` aplicado; abate saldo; `ATENDIDA` com saldo zero | `_negociacao_fechada`, `dominio.py:606` |

### 4.4 Formatos

| Dado | Formato |
|---|---|
| IDs | UUID em minúsculas (DG-71) |
| Quantidades | Inteiras, de 1 a 2.147.483.647 (DG-71, colunas `INT` do BDSD) |
| Dinheiro | 2 casas na API e nos eventos, `NUMERIC(18,4)` no banco, `Decimal` nas contas (RNF-01) |
| Participação | 4 casas, soma exata 1,0000 |
| Instantes | ISO 8601 em UTC |
| Unidade | A do produto: `KG`, `TON`, `UN`, `CX` ou `L`, sem conversão (DG-06) |

---

## 5. Requisitos funcionais

| RF | Requisito | CAs |
|---|---|---|
| RF-01 | Manter cópia das ofertas, respeitando a ordem entre tópicos | CA-01 a CA-05 |
| RF-02 | Manter cópia dos produtos | CA-06, CA-07 |
| RF-03 | Registrar demandas únicas e ocorrências de recorrentes | CA-08 a CA-11 |
| RF-04 | Cancelar demandas, inclusive o cancelamento antecipado | CA-12 a CA-14 |
| RF-05 | Calcular e expor o balanço do produto | CA-15 a CA-18 |
| RF-06 | Sugerir leilão quando a demanda excede a oferta | CA-19 a CA-21 |
| RF-07 | Vitrine pelo menor preço e ofertas aptas | CA-22 a CA-25 |
| RF-08 | Abrir negociação direta | CA-26 a CA-33 |
| RF-09 | Aceitar, alterar e sair da sugestão | CA-34 a CA-38 |
| RF-10 | Fechar o lote e publicar o leilão | CA-39 a CA-43 |
| RF-11 | Aplicar o `negociacao_fechada` | CA-44 a CA-48 |
| RF-12 | Tirar do balanço a demanda com prazo vencido | CA-49 |
| RF-13 | Consultar negociações com visibilidade por empresa | CA-50 a CA-52 |
| RF-14 | Autenticar e autorizar | CA-53, CA-54 |
| RF-15 | Consumir com segurança (DLT) | CA-55 a CA-57 |
| RF-16 | Saúde, prontidão e métricas | CA-58 |
| RF-17 | Erro inesperado no formato único | CA-59 |

---

## 6. API REST

### 6.1 Rotas

Todas sob `/api/v1/mercado`, exceto as operacionais.

| API | Método e rota | Perfil | O que faz |
|---|---|---|---|
| API-01 | `GET /health` | Público | Vivo |
| API-02 | `GET /health/ready` | Público | Banco com `alembic_version = '0003'` e os 12 tópicos no Kafka |
| API-03 | `GET /metrics` | Público | Métricas Prometheus |
| API-04 | `GET /produtos/{produtoId}/balanco` | Comprador e fornecedor | Totais e situação do balanço |
| API-05 | `GET /produtos/{produtoId}/ofertas?demandaId=` | Comprador e fornecedor | Vitrine; `apta` só com a demanda do comprador |
| API-06 | `GET /demandas/{demandaId}` | Comprador (dono) | Saldo, em negociação e saldo negociável |
| API-07 | `POST /negociacoes` | Comprador | Abre a direta (`Idempotency-Key`) |
| API-08 | `GET /negociacoes` | Comprador e fornecedor | Lista com filtro por modo e situação |
| API-09 | `GET /negociacoes/{negociacaoId}` | Comprador e fornecedor | Formação original da negociação |
| API-10 | `GET /sugestoes-leilao` | Fornecedor | Sugestões ativas em que ele é elegível ou está no lote |
| API-11 | `POST /sugestoes-leilao/{sugestaoId}/aceites` | Fornecedor | Entra no lote (`Idempotency-Key`) |
| API-12 | `PUT /sugestoes-leilao/{sugestaoId}/aceites/{fornecimentoId}` | Fornecedor | Altera a quantidade no lote |
| API-13 | `DELETE /sugestoes-leilao/{sugestaoId}/aceites/{fornecimentoId}` | Fornecedor | Sai do lote |

As rotas estão em `app/http.py:287` a `:391`.

### 6.2 Quem vê o quê

| Dado | Comprador | Fornecedor |
|---|---|---|
| Preço, fornecedor e disponível das ofertas | Sim (DG-49) | Sim (DG-49) |
| Indicação "apta" | Só com uma demanda dele | Não |
| Balanço | Só totais | Só totais (DG-50) |
| Demanda | Só as dele (outra empresa: 404) | Nunca |
| Direta | As dele | As com ofertas dele |
| Leilão | Todos | Todos |
| Sugestão de leilão | Nunca | Elegível ou no lote, sem nomes de outros fornecedores |

### 6.3 Exemplo: abrir uma direta

```http
POST /api/v1/mercado/negociacoes
Authorization: Bearer <JWT com active_scope BUYER>
Idempotency-Key: 5a3c8e5e-7d1f-4a51-9c0f-6a2b1f0d9e11

{ "demandaId": "…", "fornecimentoId": "…", "quantidade": 15, "compraImediata": false }
```

Resposta `201 Created`, com `Location: /api/v1/mercado/negociacoes/{negociacaoId}`. Na mesma transação, a outbox recebe o `modo_negociacao_definido` com `modo = VENDA_DIRETA`.

### 6.4 Erros

Todos em `application/problem+json` (RFC 7807), com 8 campos: `type`, `title`, `status`, `codigo`, `detail`, `instance`, `correlationId` e `timestamp` (RNF-02). Ordem de verificação: token → contexto → escopo → validação → recurso → idempotência → regras de domínio.

| Código | Status | Exemplo |
|---|---|---|
| `TOKEN_INVALIDO` | 401 | Sem token, assinatura, emissor ou audiência inválidos |
| `CONTEXTO_NAO_SELECIONADO` | 403 | Token sem empresa e perfil escolhidos |
| `ACESSO_NEGADO` | 403 | Perfil errado para a rota |
| `VALIDACAO_INVALIDA` | 422 | Quantidade fracionária, UUID inválido |
| `DEMANDA_NAO_ENCONTRADA`, `PRODUTO_NAO_ENCONTRADO`… | 404 | Recurso inexistente ou de outra empresa |
| `CONFLITO_DE_INTERESSE` | 403 | Oferta da própria empresa |
| `QUANTIDADE_ACIMA_DO_SALDO`, `QUANTIDADE_INDISPONIVEL` | 422 | Quantidade maior que o saldo negociável ou o disponível livre |
| `SUGESTAO_ENCERRADA`, `FORNECEDOR_EM_LEILAO` | 409 | Janela fechada; fornecedor já em leilão do produto |
| `IDEMPOTENCIA_CONFLITO` | 409 | Mesma chave com corpo diferente |
| `DEPENDENCIA_INDISPONIVEL` | 503 | Banco ou JWKS fora do ar |

### 6.5 Correlação e idempotência

- O `X-Correlation-Id` recebido é devolvido. Se não vier, é gerado. Ele também vai nos logs e nos eventos.
- Nos `POST`, a `Idempotency-Key` guarda a resposta por 24 h. A mesma chave com o mesmo corpo devolve a mesma resposta, sem nova negociação nem novo evento. Com outro corpo, `409 IDEMPOTENCIA_CONFLITO` (RN-30).

---

## 7. Integração por eventos

### 7.1 Envelope

Todo evento, consumido ou publicado, tem o envelope do kit da turma: `eventId`, `eventType` (igual ao tópico), `eventVersion`, `timestamp`, `source`, `correlationId`, `aggregateId` e `payload` (`CONTRACTS.md`). Os schemas e exemplos ficam em `docs/mercado/contratos/`.

### 7.2 Eventos consumidos

| Tópico | Produtor | O que o Mercado faz | Por que consome |
|---|---|---|---|
| `produto_cadastrado`, `produto_atualizado` | Produtos | Grava nome e unidade | A unidade é a régua do balanço; evento em outra unidade vai para a DLT |
| `fornecimento_criado`, `fornecimento_atualizado` | Fornecimento | Grava a oferta | É o lado da oferta do matching; o preço ordena a vitrine e define a aptidão |
| `estoque_atualizado` | Fornecimento | Atualiza o disponível | Não mostrar nem negociar estoque que não existe mais |
| `demanda_criada` | Compra e Demanda | Cria a demanda única ou guarda o modelo recorrente | É o lado da demanda do matching |
| `demanda_recorrente_gerada` | Compra e Demanda | Cada ocorrência vira demanda | A recorrência só vira compra quando gera ocorrência |
| `demanda_cancelada` | Compra e Demanda | Cancela, ou guarda o cancelamento antecipado | Tirar do balanço o que não será mais comprado |
| `negociacao_fechada` | Negociação | Encerra a negociação e abate o saldo | Fecha o ciclo: sem ele, a demanda ficaria "em negociação" para sempre |

Os eventos de oferta guardam dois instantes, `dadosAtualizadosEm` e `estoqueAtualizadoEm`. Assim, um evento mais velho que o gravado é ignorado, porque o Kafka não garante ordem entre tópicos (RN-01). Os handlers estão em `dominio.py:347` (`consumir`) e `:409` (`_aplicar`).

### 7.3 Eventos publicados

| Tópico | Quando | Quem consome | Por que publica |
|---|---|---|---|
| `modo_negociacao_definido` | Direta aberta (API-07) e lote fechado (T1) | Negociação | É a decisão do passo 5: o modo, as ofertas, as quantidades, os preços, a participação e o `negociacaoId` que todos passam a usar |
| `leilao_iniciado` | Só no T1, logo depois do anterior | Negociação | Regras do leilão que só o Mercado calcula: preço inicial, incremento, início e fim (T2) e os fornecedores do lote |
| `mercado.dlt` | Mensagem inválida, ou que falhou 3 vezes | Operação e QA | Não travar o consumo nem perder a mensagem com erro |

Toda mensagem, exceto a DLT, usa `key = negociacaoId`. Assim os eventos da mesma negociação ficam em ordem dentro do tópico (RNF-03).

### 7.4 Fluxo de um leilão com dois fornecedores

| # | Evento ou ação | Efeito |
|---|---|---|
| 1 | Ofertas: A com 40 t a R$ 12,00/t e B com 25 t a R$ 12,00/t; demandas somando 100 t | Balanço `DEMANDA_EXCEDENTE`; sugestão `ABERTA` |
| 2 | A aceita com 40 t e escolhe 2 h de leilão | Sugestão `EM_FORMACAO`; janela de 60 min |
| 3 | B aceita com 25 t | Todos os elegíveis no lote: fecha na hora (T1) |
| 4 | T1 | Preço inicial R$ 780,00; incremento R$ 7,80; participações 0,6154 e 0,3846; `encerraEm` = T1 + 2 h |
| 5 | Mercado publica `modo_negociacao_definido` e `leilao_iniciado` | Negociação pede as reservas e libera os lances quando todas estiverem confirmadas |
| 6 | `negociacao_fechada` com `ENCERRADO` | Negociação `CONCLUIDA`; saldo da demanda indicada abatido |

### 7.5 Garantias de entrega

- **Publicação durável (RNF-10):** o evento é gravado na `mercado.outbox` na mesma transação da mudança (`postgres.py:358`). O publicador lê com `FOR UPDATE SKIP LOCKED` e envia com `acks=all` e produtor idempotente (`kafka.py:33` e `:119`).
- **Consumo idempotente (RN-31):** o `eventId` vai para `mercado.processed_events` na mesma transação do efeito.
- **Retentativas e DLT (RN-32):**
  - mensagem inválida vai direto para a `mercado.dlt`;
  - erro inesperado tem até 3 execuções, com esperas de 1 s e 2 s, e depois a DLT;
  - banco fora do ar não confirma o offset, e a mensagem é reentregue (DG-57).

---

## 8. Segurança

| Item | Como funciona |
|---|---|
| Autenticação | JWT RS256 do Identity, com `kid`; chave pública do JWKS (`http://usuarios-service:8101/.well-known/jwks.json`) com cache de 1 h (`jwks.py`) |
| Claims conferidas | `iss = identity-service`, `aud = b2b-platform`, `sub`, `exp`; contexto `view_mode = SINGLE`, `tenant_id` (UUID da empresa) e `active_scope` (`http.py:120` a `:151`) |
| Autorização | `BUYER` ou `SUPPLIER` por rota; `CARRIER` e `TENANT_ADMIN` recebem 403 |
| Sigilo entre empresas | Demanda só ao dono; balanço só com totais; sugestão sem nomes de outros fornecedores (RNF-09) |
| Conflito de interesse | Oferta da própria empresa nunca é apta nem pode ser negociada (RN-14) |
| Kafka | `SASL_SSL` com SCRAM-SHA-256 e certificado da Infra; configuração inválida interrompe a subida sem mostrar a senha |
| Banco | Role `svc_mercado` só com DML; sem `CREATE` |
| Imagem | Usuário não root `65532`; varredura do Trivy antes do deploy |

---

## 9. Persistência e consistência

### 9.1 Onde cada dado fica

Tudo no schema `mercado`, no banco único `portal_b2b`. Na AWS, o schema foi criado pela migration `011_mercado_provisorio.sql` do grupo de Banco, idêntica ao Alembic 0001–0003 do serviço, com `mercado.alembic_version = '0003'`. Localmente, quem cria é o Alembic.

| Tabela | Conteúdo |
|---|---|
| `produto`, `oferta`, `demanda`, `demanda_modelo` | Cópias locais montadas pelos eventos |
| `cancelamento_antecipado` | Cancelamento que chegou antes da demanda |
| `sugestao_leilao`, `aceite_leilao` | Sugestão, janela de adesão, duração e aceites |
| `negociacao`, `negociacao_item` | Negociações definidas pelo Mercado e a formação original |
| `produto_lock` | Trava por produto entre as réplicas |
| `processed_events`, `idempotency_keys`, `outbox` | Tabelas técnicas de consistência |

O Mercado não lê nem grava tabelas de outros serviços na AWS. A leitura do `public` existe atrás da flag `MERCADO_BDSD_HIBRIDO`, desligada (ADR-024).

### 9.2 Consistência

- **Por produto:** toda mudança trava a linha do produto em `produto_lock` com `SELECT … FOR UPDATE` (`postgres.py:215`). Isso garante no máximo uma sugestão ativa por produto e aceites que nunca passam do estoque (RNF-06).
- **IDs de demanda e chaves de idempotência:** `pg_advisory_xact_lock`.
- **Prazos:** o agendador roda a cada 1 s nas duas réplicas (`main.py:129`). Ele é idempotente, e por isso o lote fecha uma vez só (RNF-07).
- **Evento e estado:** são gravados na mesma transação (outbox). Não existe estado sem evento nem evento sem estado.

---

## 10. Tratamento de falhas

| Falha | Comportamento |
|---|---|
| Banco fora do ar | API responde `503 DEPENDENCIA_INDISPONIVEL`; o consumidor não confirma o offset e tenta de novo; `/health/ready` dá 503 |
| Kafka fora do ar | Eventos ficam na outbox até o broker voltar; `/health/ready` dá 503 |
| JWKS fora do ar | `503 DEPENDENCIA_INDISPONIVEL` nas rotas protegidas; as chaves em cache continuam valendo |
| Evento inválido | Vai direto para a `mercado.dlt` com o motivo |
| Erro inesperado no consumo | 3 execuções e depois a DLT |
| Evento repetido | Descartado pelo `processed_events` |
| Evento fora de ordem entre tópicos | Ignorado se for mais velho que o gravado |
| Cancelamento antes da criação | Guardado e aplicado quando a demanda chega |
| Fechamento repetido ou de negociação desconhecida | Ignorado (RN-25) |
| Réplica cai no meio da publicação | Outra réplica publica da outbox com o mesmo `eventId` |
| Erro não tratado na API | `500 ERRO_INTERNO` no formato RFC 7807, sem detalhe interno |

---

## 11. Observabilidade

| Item | Detalhe |
|---|---|
| Métricas (`/metrics`) | `http_requests_total` e `http_request_duration_seconds` no padrão do kit, `mercado_eventos_consumidos_total`, `mercado_outbox_pendentes`, `mercado_sugestoes_ativas` |
| Rastreio | OpenTelemetry com spans HTTP e Kafka; o `traceparent` recebido no cabeçalho Kafka segue para o que o Mercado publica (`telemetria.py`) |
| Logs | Com `correlationId` em toda linha de requisição e de evento |
| Cabeçalhos | `X-Correlation-Id` em toda resposta; o gateway acrescenta `X-Service-Name` e `X-Served-By` |
| Prontidão | `/health/ready` confere o banco (`alembic_version = '0003'`) e os 12 tópicos |

---

## 12. Implantação

### 12.1 Pipeline

O workflow [`deploy-mercado.yml`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/.github/workflows/deploy-mercado.yml) segue o modelo da Infraestrutura:

1. roda a suíte de testes e o fluxo real (PostgreSQL e Redpanda) antes de tudo (`3fb68a6`, resposta ao risco R-01 do QA);
2. constrói a imagem, cujo estágio de teste roda a suíte de novo;
3. varre a imagem com o Trivy (`v0.36.0`, fixado por commit);
4. publica no ECR;
5. faz *rolling update* pelo SSM: atualiza a `app1`, espera ficar saudável e só então atualiza a `app2`.

### 12.2 Configuração

| Variável | Uso | Valor na AWS |
|---|---|---|
| `DATABASE_URL` | Conexão como `svc_mercado` | Do Secrets Manager, com `sslmode=require` |
| `MIGRATION_DATABASE_URL` | Roda o Alembic ao subir, se presente | Ausente (schema vem do BDSD) |
| `KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_*`, `KAFKA_SSL_CAFILE` | Kafka | Cluster Redpanda com `SASL_SSL` |
| `JWKS_URL`, `JWT_ISSUER`, `JWT_AUDIENCE` | Validação do token | Identity interno; `identity-service`; `b2b-platform` |
| `LEILAO_JANELA_ADESAO_MINUTOS` | Janela de adesão | 60 (padrão) |
| `LEILAO_DURACAO_HORAS` | Duração padrão do leilão | 24 (padrão) |
| `LEILAO_INCREMENTO_MINIMO_PERCENTUAL` | Incremento mínimo | 1 (padrão) |
| `EXCESSO_DEMANDA_MINIMO_PERCENTUAL` | Gatilho da sugestão | 0 (padrão) |
| `MERCADO_BDSD_HIBRIDO` | Leitura do `public` | Desligada |
| `PORT` | Porta | 8105 |

### 12.3 Execução local

- `docker compose -f services/mercado-service/compose.mercado.yml up`: serviço, PostgreSQL e Redpanda.
- `compose.demo.yml`: demonstração com gateway, duas réplicas, Redpanda Console e o script de população (`demo/popular.py`). Também roda o `test_fluxo_real.py`.

---

## 13. Testes e validação

### 13.1 Testes automatizados

| Arquivo | O que cobre | Funções |
|---|---|---|
| `test_aceitacao_dominio.py` | Os critérios de aceitação da ESP, pelas portas, em memória | 63 |
| `test_http.py` | Rotas, autenticação, ordem de erros, RFC 7807, idempotência | 29 |
| `test_revisao.py` | Correções das duas revisões independentes do código | 14 |
| `test_decisoes.py` | Decisões DG-59 a DG-69 e casos de borda | 13 |
| `test_bdsd.py` | Leitura do `public` do BDSD com PostgreSQL real (flag ligada) | 11 |
| `test_contratos.py` | Schemas e exemplos dos eventos, iguais aos dos parceiros | 11 |
| `test_kafka_seguranca.py` | `SASL_SSL`, sem expor a senha | 11 |
| `test_dominio.py` | Contas puras: valor, incremento, participação, gatilho, lote | 10 |
| `test_telemetria.py` | `traceparent` e métricas | 5 |
| `test_duracao_leilao.py` | Duração escolhida pelo fornecedor (PROF-13) e duração em minutos (DG-73) | 11 |
| `test_duracao_minutos_postgres.py` | Duração em minutos com PostgreSQL real: fim gravado e recusa sem nada gravado | 4 |
| `test_fluxo_real.py` | Fluxo com gateway, duas réplicas e Redpanda: direta com entrega repetida, lote que fecha e publica, DLT | 4 |
| `test_migracoes.py` | Versão da migração igual à exigida pela prontidão | 1 |

Com os casos parametrizados, são **271 testes**. Com PostgreSQL, **267 passam**; os 4 do fluxo real só rodam no `compose.demo.yml`, onde também passam. Sem PostgreSQL, 243 passam e 28 ficam para os ambientes com banco. Os testes do Mercado no `main` foram rodados de novo em 14/12, no commit `3ca1fff`. A suíte roda dentro do pipeline: sem ela verde, nada vai para a AWS.

Em 07/12 também se conferiu que a migration 011 do BDSD gera o mesmo schema do Alembic 0003. A comparação foi feita com `pg_dump` num PostgreSQL real e deu idêntica. A suíte de aceitação, rodando com o repositório real conectado como `svc_mercado` sobre a 011, deu o mesmo resultado, teste a teste, que sobre o schema do Alembic.

### 13.2 Avaliação do grupo de Teste e Qualidade

A dupla de QA avaliou o serviço sobre a ESP v0.14. Resultado: **aprovado com ressalvas, com os 59 critérios avaliados atendidos (100%)** e limite inferior de 95,0% pelo intervalo de Clopper-Pearson, acima da meta de 85%.

- **E-01:** os exemplos de eventos do Pedidos eram rejeitados pelos schemas do Mercado. Foi corrigido no Pedidos (`e20c75b`) e confirmado no reteste.
- **R-01:** o deploy publicava sem rodar os testes. Foi corrigido em `3fb68a6`.

O relatório da dupla está no repositório `AmandaBfa/AED---Processo-e-Artefato-SD-`.

### 13.3 Testes no ambiente da AWS (07/12/2026, só leitura)

| Teste | Esperado | Obtido |
|---|---|---|
| `GET /health/ready?full=true` no ALB (agregado do gateway) | `mercado-service:8105` UP | `HTTP 200`; banco UP; Redpanda 3/3 brokers |
| `GET /api/v1/mercado/negociacoes` sem token | 401 | 401 `TOKEN_INVALIDO`, em `application/problem+json`, com os 8 campos |
| Roteamento pelo gateway | Mercado | `X-Service-Name: mercado-service`; `X-Served-By: app1` |
| `X-Correlation-Id` | Igual ao `correlationId` do corpo | Igual |
| Login de demonstração no Identity | Token | 401: os usuários do seed de demonstração não existem no RDS novo |

Em 07/12 não foi possível testar na AWS o fluxo autenticado nem uma negociação completa: faltavam usuários no Identity da AWS e dados publicados pelos serviços reais. Os dois fluxos foram testados em 10/12 (abaixo). Desde a noite de 10/12, a API só responde pelo domínio oficial `https://portal-b2b.printf-pedro.com.br` (o ALB direto devolve 403), e o `/health/ready` público não mostra mais o detalhe de cada serviço.

#### Fluxo completo na AWS (10/12/2026, pela API)

| Fluxo | Passos | Resultado |
|---|---|---|
| Venda direta (teste do Pedidos) | Produto e oferta do vendedor da Matriz; demanda do comprador da Filial; oferta apta e compra imediata (`POST /api/v1/mercado/negociacoes`, 201) | Pedido em `VENDA_CONCLUIDA`, depois `AGUARDANDO_FRETE`, com o frete aberto na Logística. Demanda `75c0d6ba-a1f5-4969-92d3-4f2019e0a817`, negociação `021be4cc-7641-47de-96e6-7ab7c682e5a6`, pedido `0ae0a84f-4d62-43de-9b48-71978a47fd48` |
| Leilão | Soja (TON): demanda de 48 contra 38 de oferta, `DEMANDA_EXCEDENTE` e sugestão aberta; aceite do vendedor da Matriz com 10 TON e 1 h, que fechou o lote na hora (único fornecedor elegível); `LEILAO_DIRETO` com preço inicial de R$ 1.000,00 e incremento de R$ 10,00; reserva confirmada na Negociação e lance da Filial | Encerrado pela Negociação às 19h04 e `CONCLUIDA` no Mercado 128 ms depois; saldo da demanda de 48 para 38; pedido em `VENDA_CONCLUIDA`. Negociação `73e5a484-2df3-435f-a57e-ae9191a654f2`, demanda `76e79f36-aede-4896-94c1-5eaff9d65f5d`, pedido `09be9576-30fb-452a-87c2-1e739a921524` |

No relatório diário do QA de 10/12, o grupo passou nas 27 verificações automáticas feitas na AWS.

#### Fluxo completo pelo portal (14/12/2026)

Feito pelas telas do portal publicado, com o vendedor da Matriz e o comprador da Filial. Só o aceite com minutos foi pela API, porque o formulário ainda não tinha o campo.

| Passo | Resultado |
|---|---|
| Produto "Café conilon em grão CN-2614" (KG) e oferta da Matriz de 80 kg a R$ 38,00 | Balanço com 80 kg de oferta e `SEM_DEMANDA`; oferta na vitrine. Produto `2d504629-1c5e-48e2-a6aa-b4a00dc2031d` |
| Demanda de 20 kg (`7f971a7e-b152-4d49-ad24-a635844eb7ad`) | `OFERTA_SUFICIENTE` (80 × 20) e oferta apta |
| Venda direta de 20 kg com compra imediata | Venda fechada pela Negociação, R$ 760,00, estoque confirmado e pedido criado. Negociação `cdd6439c-4f6f-4110-9e6a-27603cb194a2` |
| Demanda de 120 kg (`8b608353-ac5a-4d45-b7dd-aaaad7a4d2be`) | `DEMANDA_EXCEDENTE` (oferta 60 × demanda 120) e sugestão `91ac5870-ac37-4e11-865b-d9f5c3bbcb40` visível ao vendedor |
| Aceite de 60 kg com `duracaoLeilaoMinutos = 3` (API-11) | `CONVERTIDA` na resposta, com `duracaoLeilaoMinutos` 3 e `duracaoLeilaoHoras` nulo: o lote fechou no aceite (único fornecedor elegível). Leilão `f9a30b6b-b692-4eeb-9ca3-bfdee7bd85c8`, preço inicial R$ 2.280,00 e incremento de R$ 22,80 |
| Lances da Filial (R$ 2.280,00 e R$ 2.400,00) e fim dos 3 min | Encerrado com venda pela Negociação às 13h14; `CONCLUIDA` no Mercado; pedido de R$ 2.400,00; saldo da demanda de 120 para 60 e balanço `SEM_OFERTA` |
| Aceite em minutos pela tela, depois da UI-UX#35 | Produto "Café em grão RB-4827": lote de 80 kg a R$ 150,00/kg, preço inicial R$ 12.000,00, incremento R$ 120,00 e encerramento 3 min depois do aceite |

### 13.4 Requisitos não funcionais

| RNF | Requisito | Situação |
|---|---|---|
| RNF-01 | Aritmética exata com `Decimal` | Atendido (testes de domínio com os exemplos da ESP) |
| RNF-02 | Formato único de erro | Atendido (testes HTTP) e conferido na AWS |
| RNF-03 | Ordem e contrato dos eventos publicados | Atendido (aceitação, contratos e schemas) |
| RNF-04 | Regras sem dependência de infraestrutura | Atendido (portas e dublês) |
| RNF-05 | Consumo idempotente com o serviço real | Atendido (fluxo real com entrega repetida) |
| RNF-06 | Concorrência com duas réplicas | Atendido (trava por produto; revisão independente) |
| RNF-07 | Lote fecha uma vez só, até 2 s depois da janela | Atendido (fluxo real com duas réplicas e agendador) |
| RNF-08 | Latência com carga (p95 ≤ 500 ms na leitura) | **Não executado na AWS**; o QA mediu tempos num notebook |
| RNF-09 | RBAC e sigilo entre empresas | Atendido (aceitação e HTTP) e conferido na AWS sem token |
| RNF-10 | Publicação durável | Atendido (outbox; publicação retomada por outra réplica) |
| RNF-11 | Disponibilidade e prontidão | Atendido (prontidão com banco e Kafka) e conferido na AWS |

### 13.5 Demonstração

O `compose.demo.yml` sobe o serviço com gateway, duas réplicas e Redpanda. O `demo/popular.py` publica os eventos dos parceiros no formato combinado: produtos, ofertas e demandas. Com isso, a vitrine, o balanço, a sugestão, o lote e o `leilao_iniciado` podem ser mostrados sem depender dos outros serviços, como pede a regra de demonstração do professor. No portal publicado, as telas do grupo de UX usam a API real do Mercado desde 11/12 (commit `0caf4f5` do portal), com os campos corrigidos e o aceite em minutos desde 14/12 (UI-UX#35, commit `e161846`).

---

## 14. Registro de decisões (ADRs)

Formato de cada decisão: contexto, decisão, alternativas, consequências, evidência no código e situação.

### Índice

| ADR | Decisão | Origem | Situação |
|---|---|---|---|
| 001 | O Mercado decide o modo; não conduz a negociação | DG-30, DG-51, DG-52 | Confirmada pelo grupo |
| 002 | Integração só por eventos, com cópia local | DG-03, DG-05, DG-43 | Aceita |
| 003 | O comprador escolhe a oferta; atendimento parcial e diretas simultâneas | DG-30, DG-32, DG-33 | Confirmada pelo professor |
| 004 | Vitrine pelo menor preço, com preços públicos | PROF-06, DG-49 | Confirmada pelo professor |
| 005 | Gatilho da sugestão: qualquer excesso de demanda | DG-01, DG-07 | Aceita |
| 006 | Sugestão como janela de formação do lote | DG-10, DG-14, DG-15, DG-18 | Aceita |
| 007 | Janela de adesão de 60 min e fechamento antecipado | DG-13, RN-21 | Aceita |
| 008 | Duração do leilão escolhida pelo fornecedor, 24 h por padrão | PROF-13, DG-70 | Confirmada pelo professor |
| 009 | Lance no lote inteiro; preço inicial pela soma ponderada | PROF-04, PROF-05, DG-11, DG-19 | Confirmada pelo professor |
| 010 | Incremento de 1% e participação pelo maior resto | DG-20, DG-22, DG-23 | Confirmada pela Negociação |
| 011 | Separação local da quantidade aceita | DG-10, DG-17 | Aceita |
| 012 | Reserva do lote pela Negociação antes dos lances | DG-51 | Confirmada pela Negociação |
| 013 | Compra imediata pelo preço da oferta | DG-58 | Confirmada pela Negociação |
| 014 | `negociacao_fechada` consumido; `lance_realizado` não | DG-40, DG-41 | Confirmada pela Negociação |
| 015 | Unidade do produto, sem conversão | DG-06 | Aceita |
| 016 | Sigilo da demanda; balanço só com totais | DG-50 | Aceita |
| 017 | Outbox transacional | RNF-10 | Aceita |
| 018 | Consumo idempotente, ordem por instantes e DLT | RN-01, RN-31, RN-32, DG-57, DG-62 | Aceita |
| 019 | Trava por produto e agendador idempotente | DG-68, DG-69 | Aceita |
| 020 | Token RS256 validado localmente | INT-MRC-07 | Confirmada pelo Identity |
| 021 | Idempotência nos `POST` | RN-30 | Aceita |
| 022 | Quantidades inteiras e IDs UUID | DG-71 | Aceita |
| 023 | Schema `mercado` criado pelo BDSD (011), sem `public.mercado` | INT-MRC-06 | Confirmada pelo grupo de Banco |
| 024 | Leitura do `public` atrás de flag, desligada | DG-72 | Aceita, desligada na AWS |
| 025 | O Mercado não grava no `public` | BDSD#12, D55 e D59 da Negociação | Aceita |
| 026 | Portas e adaptadores, com especificação ERS-LLM | DG-36 | Aceita |
| 027 | Observabilidade com OpenTelemetry e Prometheus | v0.15 da ESP | Aceita |
| 028 | Deploy com testes, Trivy e atualização de uma instância por vez; Kafka seguro | v0.17 e v0.20 da ESP | Aceita |

### ADR-001: O Mercado decide o modo; não conduz a negociação

- **Contexto:** no diagrama, o bloco 5 "calcula oferta vs demanda, define modo de negociação e inicia leilões quando necessário". O bloco 6 trata de lances, propostas e regras do leilão.
- **Decisão:** o Mercado valida, forma o lote e publica a decisão (`modo_negociacao_definido` e `leilao_iniciado`) com um `negociacaoId` novo. A Negociação conduz tudo o que vem depois.
- **Alternativas:** o Mercado conduzir o leilão; a Negociação formar o lote.
- **Consequências:** fronteira clara entre os serviços. O Mercado só conhece a formação original; o lote vigente fica na Negociação.
- **Evidência:** `abrir_direta` e `_fechar_lote` em `app/dominio.py`; tela "Negociações do Mercado" (API-09).
- **Situação:** Confirmada pelo grupo (ESP-NEG-001 v1.2, 19/11).

### ADR-002: Integração só por eventos, com cópia local

- **Contexto:** o kit proíbe chamadas síncronas entre APIs nos fluxos de negócio. O Mercado precisa de produtos, ofertas e demandas para decidir.
- **Decisão:** manter cópias locais montadas pelos eventos (*database per service*). A única chamada síncrona é o JWKS.
- **Alternativas:** consultar Fornecimento e Demanda por HTTP a cada decisão; ler direto as tabelas dos outros serviços.
- **Consequências:** o Mercado decide mesmo com um parceiro fora do ar. A consistência é eventual, e a ordem entre tópicos é tratada na ADR-018.
- **Evidência:** handlers `_oferta`, `_estoque`, `_demanda_criada` em `app/dominio.py`; não há cliente HTTP de negócio no código.
- **Situação:** Aceita.

### ADR-003: O comprador escolhe a oferta; atendimento parcial e diretas simultâneas

- **Contexto:** o professor separa a direta (oferta suficiente) do leilão (demanda excedente). Um pareamento automático tiraria a escolha do comprador.
- **Decisão:** o comprador escolhe a oferta na vitrine e a quantidade. A demanda tem saldo, uma oferta pode atender parte dela, e várias diretas podem estar abertas ao mesmo tempo, limitadas ao saldo negociável.
- **Alternativas:** pareamento automático pelo menor preço; uma direta por vez; só atendimento integral.
- **Consequências:** mais controle para o comprador. O Mercado precisa controlar o "em negociação" da demanda.
- **Evidência:** `abrir_direta` (`dominio.py:860`), `saldo_negociavel` (`:68`); RN-14 e RN-15.
- **Situação:** Confirmada pelo professor (status report).

### ADR-004: Vitrine pelo menor preço, com preços públicos

- **Contexto:** o professor descreveu o "leilão reverso" como mostrar o menor preço quando a oferta supera a demanda, e não como um evento programado (PROF-06).
- **Decisão:** a vitrine ordena pelo menor preço (empate pelo maior disponível e depois a oferta mais antiga). Preço e fornecedor são públicos para compradores e fornecedores, como num marketplace.
- **Alternativas:** um tópico `LEILAO_REVERSO`; esconder os preços dos concorrentes.
- **Consequências:** sem evento extra. O fornecedor vê a concorrência e pode reajustar o preço.
- **Evidência:** `chave_vitrine` (`dominio.py:109`), `vitrine` (`:787`).
- **Situação:** Confirmada pelo professor.

### ADR-005: Gatilho da sugestão: qualquer excesso de demanda

- **Contexto:** era preciso definir quando a demanda "supera" a oferta.
- **Decisão:** oferta > 0 e demanda > oferta × (1 + `EXCESSO_DEMANDA_MINIMO_PERCENTUAL`/100), com padrão 0%. A sugestão acompanha o balanço em tempo real, sem expirar por tempo. Com oferta zero não há sugestão, porque não existe com quem formar lote.
- **Alternativas:** margem mínima fixa; tempo mínimo com a sugestão aberta.
- **Consequências:** a sugestão aparece e some conforme o balanço. A margem é configurável sem mudar código.
- **Evidência:** `gatilho_sugestao` (`dominio.py:97`), `_recalcular` (`:273`).
- **Situação:** Aceita.

### ADR-006: Sugestão como janela de formação do lote

- **Contexto:** o professor permite reunir ofertas de vários fornecedores num leilão (PROF-02), mas cada fornecedor escolhe se participa.
- **Decisão:** a sugestão é a janela em que cada fornecedor entra por conta própria, com a quantidade que escolher (até o disponível livre), e pode alterar ou sair até T1. Um lote com um único fornecedor é válido.
- **Alternativas:** inclusão automática; aceite irrevogável; sempre todo o disponível.
- **Consequências:** adesão voluntária e flexível. O lote só fica fixo em T1.
- **Evidência:** `aceitar` (`dominio.py:930`), API-11 a API-13; RN-17 a RN-20.
- **Situação:** Aceita.

### ADR-007: Janela de adesão de 60 min e fechamento antecipado

- **Contexto:** sem um prazo, o lote nunca fecharia. Esperar o prazo inteiro também atrasaria lotes que já estão completos.
- **Decisão:** o primeiro aceite abre a janela (`LEILAO_JANELA_ADESAO_MINUTOS`, padrão 60). O lote fecha no que vier primeiro:
  - (a) a janela vence;
  - (b) todos os fornecedores elegíveis entraram no lote;
  - (c) o gatilho ficou falso.
- **Alternativas:** janela fixa sem fechamento antecipado; o fornecedor fechar manualmente.
- **Consequências:** lote completo não espera. O agendador roda a cada 1 s.
- **Evidência:** `_fechar_lote` (`dominio.py:300`), `executar_prazos` (`:642`), `main.py:129`.
- **Situação:** Aceita.

### ADR-008: Duração do leilão escolhida pelo fornecedor, 24 h por padrão

- **Contexto:** em 27/11 o professor pediu que a duração pudesse ser padrão ou escolhida pelo fornecedor (PROF-13).
- **Decisão:** o primeiro aceite pode trazer `duracaoLeilaoHoras` (inteiro de 1 a 999.999). Sem ele, vale `LEILAO_DURACAO_HORAS` (24). T2 = T1 + duração. Os aceites seguintes não mudam a duração.
- **Alternativas:** duração fixa; escolha por votação dos fornecedores.
- **Consequências:** o `encerraEm` vai no `leilao_iniciado`, e a Negociação encerra em T2. Para demonstrar o fim de um leilão na apresentação, a v0.23 aceita também `duracaoLeilaoMinutos` (1 a 59), só no primeiro aceite e quando ele já fecha o lote, isto é, com um único fornecedor elegível (DG-73). Com vários fornecedores, vale a duração em horas, porque a coluna da sugestão no banco do grupo de Banco só guarda horas inteiras.
- **Evidência:** migração `0002_duracao_leilao.py`; `tests/test_duracao_leilao.py`.
- **Situação:** Confirmada pelo professor.

### ADR-009: Lance no lote inteiro; preço inicial pela soma ponderada

- **Contexto:** o professor definiu o lance no lote inteiro (PROF-05) e o lance inicial pela soma ponderada (PROF-04).
- **Decisão:** preço inicial = Σ (quantidade × preço) dos itens; ele é o mínimo do primeiro lance. Não há lance parcial.
- **Alternativas:** preço uniforme aceito ao entrar; leilão de várias unidades.
- **Consequências:** cada fornecedor recebe, no mínimo, o próprio preço. Quem precisa de parte do lote usa a direta.
- **Evidência:** `montar_lote` (`dominio.py:143`); `precoInicial` no `leilao_iniciado`.
- **Situação:** Confirmada pelo professor.

### ADR-010: Incremento de 1% e participação pelo maior resto

- **Contexto:** a Negociação precisa de um incremento mínimo e de uma proporção para ratear o valor vencedor. Arredondamentos simples fazem a soma dar 0,9999.
- **Decisão:** incremento = max(0,01; `precoInicial` × 1%). Participação = `valorItem / precoInicial`, com 4 casas, pelo método do maior resto para a soma dar exatamente 1,0000. O rateio do valor vencedor usa a proporção exata do valor, não a participação arredondada.
- **Alternativas:** incremento fixo em reais; participação truncada.
- **Consequências:** soma sempre exata. A Negociação aceitou na issue #11.
- **Evidência:** `incremento_minimo` (`dominio.py:114`), `participacoes` (`:120`); `test_participacoes_dos_exemplos_da_rnf01`.
- **Situação:** Confirmada pela Negociação.

### ADR-011: Separação local da quantidade aceita

- **Contexto:** sem separação, a mesma tonelada poderia ir para o lote e para uma direta ao mesmo tempo.
- **Decisão:** a quantidade aceita sai do disponível livre da oferta enquanto o lote está em formação. Um fornecedor pode colocar parte no lote e vender o resto na direta, mas não pode estar em dois leilões abertos do mesmo produto.
- **Alternativas:** reservar no Fornecimento já no aceite; nenhuma separação.
- **Consequências:** sem venda dupla antes de T1. Em T1, cada item fica com o mínimo entre o aceito e o disponível atual.
- **Evidência:** `disponivel_livre` (`dominio.py:64`); erro `FORNECEDOR_EM_LEILAO`.
- **Situação:** Aceita.

### ADR-012: Reserva do lote pela Negociação antes dos lances

- **Contexto:** o professor manda bloquear o estoque com um pedido temporário ao criar o leilão (PROF-03).
- **Decisão:** o Mercado publica o lote em T1. A Negociação pede um pedido temporário por item (Pedidos → Fornecimento) e só libera os lances com todas as reservas confirmadas. Item recusado sai do lote, e o preço inicial é recalculado pela mesma regra.
- **Alternativas:** o Mercado pedir as reservas; reservar no aceite.
- **Consequências:** o Mercado não mexe em estoque. O lote vigente pode diferir da formação original.
- **Evidência:** `leilao_iniciado`; aviso de "formação original" na API-09; D35 da ESP-NEG-001.
- **Situação:** Confirmada pela Negociação.

### ADR-013: Compra imediata pelo preço da oferta

- **Contexto:** o comprador pode querer comprar pelo preço anunciado, sem negociar.
- **Decisão:** a API-07 aceita `compraImediata` e o repassa no `modo_negociacao_definido`. A Negociação fecha a direta pelo preço da oferta quando a reserva é confirmada.
- **Alternativas:** um modo novo de negociação.
- **Consequências:** o Mercado só transporta o sinal.
- **Evidência:** `compraImediata` na API-07, na `mercado.negociacao` e no evento.
- **Situação:** Confirmada pela Negociação (INT-MRC-10).

### ADR-014: `negociacao_fechada` consumido; `lance_realizado` não

- **Contexto:** o diagrama liga o Mercado a vários tópicos. O Mercado só precisa saber o resultado.
- **Decisão:** consumir `negociacao_fechada` para encerrar a negociação e abater o saldo (com o `demandaId` repassado pela Negociação). Não consumir `lance_realizado`. Só o primeiro fechamento de cada negociação é aplicado.
- **Alternativas:** acompanhar os lances.
- **Consequências:** menos acoplamento. O pedido à Infra para tirar o Mercado da lista do `lance_realizado`, feito na issue #9 do kit, foi atendido em 02/12.
- **Evidência:** `_negociacao_fechada` (`dominio.py:606`).
- **Situação:** Confirmada pela Negociação (D38 da ESP-NEG-001).

### ADR-015: Unidade do produto, sem conversão

- **Contexto:** ofertas e demandas precisam ser somadas na mesma régua.
- **Decisão:** a unidade é do produto. Oferta ou demanda em outra unidade vai para a DLT. Não há conversão entre `KG` e `TON`.
- **Alternativas:** converter unidades no Mercado.
- **Consequências:** a granularidade da compra é a unidade do produto. Venda fracionada exige cadastrar o produto em unidade menor.
- **Evidência:** RN-03; detalhe "Unidade diferente da do produto" na DLT.
- **Situação:** Aceita.

### ADR-016: Sigilo da demanda; balanço só com totais

- **Contexto:** a demanda de um comprador é informação comercial sensível.
- **Decisão:** a demanda só é visível ao dono (outra empresa recebe 404). O balanço mostra apenas totais. A sugestão nunca mostra nomes de outros fornecedores do lote.
- **Alternativas:** mostrar as demandas aos fornecedores.
- **Consequências:** o fornecedor sabe que falta oferta, mas não sabe quem compra.
- **Evidência:** API-04, API-06 e API-10; RNF-09.
- **Situação:** Aceita.

### ADR-017: Outbox transacional

- **Contexto:** publicar no Kafka depois do commit pode perder o evento se o serviço cair entre um passo e outro.
- **Decisão:** gravar o evento na `mercado.outbox` na mesma transação da mudança. Um publicador envia com `acks=all` e produtor idempotente.
- **Alternativas:** publicar direto depois do commit.
- **Consequências:** nenhum evento se perde. A publicação é assíncrona e tem uma pequena espera.
- **Evidência:** `gravar_outbox` (`postgres.py:358`); `kafka.py:33` e `:119`; migração `0003_outbox_traceparent.py`.
- **Situação:** Aceita.

### ADR-018: Consumo idempotente, ordem por instantes e DLT

- **Contexto:** o Kafka reentrega mensagens e não garante ordem entre tópicos diferentes.
- **Decisão:**
  - `eventId` em `processed_events` na mesma transação do efeito;
  - instantes separados para os dados e para o estoque da oferta;
  - mensagem inválida vai direto para a `mercado.dlt`;
  - erro inesperado tem 3 execuções e depois a DLT;
  - banco fora do ar não confirma o offset.
- **Alternativas:** confiar na ordem do Kafka; descartar mensagens inválidas.
- **Consequências:** nenhum efeito duplicado e nenhuma mensagem perdida em silêncio.
- **Evidência:** `consumir` (`dominio.py:347`); `adaptadores/kafka.py`; CA-55 a CA-57.
- **Situação:** Aceita.

### ADR-019: Trava por produto e agendador idempotente

- **Contexto:** duas réplicas podem processar o mesmo produto ao mesmo tempo.
- **Decisão:** toda mudança trava a linha do produto em `produto_lock`. IDs de demanda e chaves de idempotência usam `pg_advisory_xact_lock`. Depois das travas, o instante e a unidade são relidos (DG-69). O agendador de 1 s roda nas duas réplicas sem efeito duplicado.
- **Alternativas:** líder único para o agendador; travas em memória.
- **Consequências:** no máximo uma sugestão ativa por produto e exatamente um `leilao_iniciado` por lote.
- **Evidência:** `bloquear_produto` (`postgres.py:215`); `test_revisao.py`; `test_fluxo_real.py`.
- **Situação:** Aceita.

### ADR-020: Token RS256 validado localmente

- **Contexto:** o Identity publica as chaves públicas no JWKS e definiu o emissor, a audiência e os escopos (issue #27 do Identity).
- **Decisão:** validar o token localmente com a chave do JWKS (cache de 1 h). Exigir `view_mode = SINGLE`, `tenant_id` e `active_scope`, e autorizar por `BUYER` ou `SUPPLIER`.
- **Alternativas:** introspecção no Identity a cada chamada.
- **Consequências:** nenhuma chamada ao Identity por requisição. Um token revogado vale até expirar.
- **Evidência:** `http.py:120` a `:151`; `adaptadores/jwks.py`.
- **Situação:** Confirmada pelo Identity.

### ADR-021: Idempotência nos `POST`

- **Contexto:** o front pode repetir o `POST` por timeout.
- **Decisão:** `Idempotency-Key` com a resposta guardada por 24 h. A mesma chave com o mesmo corpo devolve a mesma resposta; com corpo diferente, 409.
- **Alternativas:** deduplicar pelo conteúdo.
- **Consequências:** sem negociação nem aceite duplicado.
- **Evidência:** `mercado.idempotency_keys`; `dominio.py:688`.
- **Situação:** Aceita.

### ADR-022: Quantidades inteiras e IDs UUID

- **Contexto:** o modelo único do BDSD usa `INT` para quantidade e `UUID` para os IDs (DR-BD-002).
- **Decisão:** quantidades inteiras até 2.147.483.647 na API, no consumo e na saída, e IDs em UUID minúsculo.
- **Alternativas:** manter decimais e texto livre.
- **Consequências:** compatível com o banco da turma. Quantidade fracionária responde 422.
- **Evidência:** commit `b902bb0`; ESP v0.18.
- **Situação:** Aceita.

### ADR-023: Schema `mercado` criado pelo BDSD (011), sem `public.mercado`

- **Contexto:** depois do reset da AWS, o `portal_ddl` não pode criar schemas no RDS, e o serviço dava 503. O Mercado propôs uma tabela `public.mercado` (BDSD#12).
- **Decisão do grupo de Banco:** a `public.mercado` não entra, porque as 13 tabelas do professor não mudam. O grupo criou a migration `011_mercado_provisorio.sql`, idêntica ao Alembic 0003 do serviço. Mudanças futuras no schema vêm como migration nova no BDSD, e não como revisão 0004 no Alembic.
- **Alternativas:** `public.mercado` (proposta, mantida sem merge na branch `feat/mercado-public`).
- **Consequências:** o serviço saiu do 503 sem mudar código. O schema é provisório e repete dados do `public` (seção 15).
- **Evidência:** BDSD `migrations/011_mercado_provisorio.sql`; comparação com `pg_dump` (seção 13.1).
- **Situação:** Confirmada pelo grupo de Banco (06 e 07/12).

### ADR-024: Leitura do `public` atrás de flag, desligada

- **Contexto:** o Produtos e o Fornecimento passaram a gravar no `public` e no schema `fornecimentos`.
- **Decisão:** com `MERCADO_BDSD_HIBRIDO=1`, o repositório lê produtos e ofertas do `public`. A flag fica desligada na AWS: o schema `mercado` vem da migração 011 do BDSD, e, desde a 008, `public.fornecimento` é a oferta dentro de uma negociação, gravada pela Negociação, e não a oferta do fornecedor.
- **Alternativas:** trocar de vez para o `public`.
- **Consequências:** caminho pronto e testado, sem risco para o deploy atual.
- **Evidência:** `app/adaptadores/bdsd.py`; `tests/test_bdsd.py` (11 testes com PostgreSQL real).
- **Situação:** Aceita, desligada na AWS.

### ADR-025: O Mercado não grava no `public`

- **Contexto:** no modelo do BDSD, `public.fornecimento` é "a oferta dentro de uma negociação", e `public.processo_negociacao` depende dele. Outros grupos supuseram que o Mercado gravaria essas linhas.
- **Decisão:** o Mercado só grava no schema `mercado`. Quem grava as linhas é a Negociação: ela cria o `processo_negociacao` (D55) e as ofertas em `public.fornecimento` (D59) a partir do `modo_negociacao_definido`. O preço e a quantidade dessas linhas mudam durante a negociação (contraproposta, reserva recusada), e quem conduz a negociação é a Negociação.
- **Alternativas:** o Mercado gravar `processo_negociacao` e `public.fornecimento` antes de publicar.
- **Consequências:** o evento do Mercado leva tudo de que a Negociação precisa para essas linhas. O vínculo `fornecimentos.fornecimento_oferta` dependia de permissão do grupo de Banco para quem cria o fornecimento; a migração 019 do BDSD deu essa permissão à Negociação em 10/12.
- **Evidência:** nenhum `INSERT`, `UPDATE` ou `DELETE` em tabela do `public` no código do serviço; commits `1e85310` e `a1b59d3` da Negociação.
- **Situação:** Aceita (07/12).

### ADR-026: Portas e adaptadores, com especificação ERS-LLM

- **Contexto:** o QA definiu o modelo ERS-LLM v1.2 para as especificações. As regras precisavam ser testáveis sem banco nem Kafka.
- **Decisão:** domínio puro com portas (repositório, barramento, relógio, chaves) e adaptadores substituíveis. A especificação fica em `docs/mercado/requisitos.md`, com os contratos em `docs/mercado/contratos/`.
- **Alternativas:** regras dentro das rotas.
- **Consequências:** a suíte de aceitação roda em memória em segundos, e os mesmos testes rodam com o repositório real.
- **Evidência:** `app/portas.py`; `tests/dubles.py`; RNF-04.
- **Situação:** Aceita.

### ADR-027: Observabilidade com OpenTelemetry e Prometheus

- **Contexto:** o guia de observabilidade do kit pede métricas no padrão e rastreio entre serviços.
- **Decisão:** métricas `http_requests_total` e `http_request_duration_seconds`, mais as do Mercado. Spans HTTP e Kafka, com o `traceparent` propagado nos cabeçalhos.
- **Alternativas:** só logs.
- **Consequências:** uma negociação pode ser seguida do HTTP ao evento publicado.
- **Evidência:** `adaptadores/telemetria.py`; `tests/test_telemetria.py`.
- **Situação:** Aceita.

### ADR-028: Deploy com testes, Trivy e atualização de uma instância por vez; Kafka seguro

- **Contexto:**
  - o QA apontou que o deploy publicava sem testar (R-01);
  - o kit passou a exigir a varredura do Trivy e o *rolling update*;
  - a Infra ligou o Redpanda com `SASL_SSL`.
- **Decisão:**
  - o pipeline roda a suíte e o fluxo real antes do build;
  - a imagem é varrida pelo Trivy;
  - a atualização vai para a `app1` e depois para a `app2`;
  - o cliente Kafka lê protocolo, mecanismo, usuário, senha e certificado da configuração da Infra.
- **Alternativas:** deploy direto; esperar a Infra ligar o cluster seguro para adaptar.
- **Consequências:** nenhuma imagem sem teste vai para a AWS. O serviço continua no ar durante a atualização e funciona com o cluster seguro ou sem ele.
- **Evidência:** `.github/workflows/deploy-mercado.yml`; `tests/test_kafka_seguranca.py`; commits `3fb68a6`, `9b9c6c6` e `b72f304`.
- **Situação:** Aceita.

---

## 15. Limitações conhecidas

| Item | Motivo | Efeito |
|---|---|---|
| Produtos gravados direto no banco, fora da API de Produtos | O Mercado só conhece um produto pelo `produto_cadastrado` (ADR-002); a leitura do `public` está desligada (ADR-024) | Esses produtos dão `404 PRODUTO_NAO_ENCONTRADO` na vitrine e no balanço (F-27 do QA) até serem cadastrados pela API, com unidade do contrato |
| Duração em minutos só com um fornecedor elegível | A sugestão no banco do grupo de Banco guarda horas inteiras (ADR-008, DG-73) | Com vários fornecedores, o leilão dura no mínimo 1 h |
| Schema `mercado` provisório | Decisão do grupo de Banco (ADR-023) | `produto`, `oferta` e `demanda` repetem dados do `public` até a migration que enxuga o schema |
| Uma demanda pode ter várias diretas | Regra do Mercado (ADR-003) | No modelo do `public`, `demanda.fornecimento_id` é uma coluna só; o saldo e o "em negociação" precisam continuar no Mercado |
| Token revogado aceito até expirar | Validação local (ADR-020) | Depois de logout ou bloqueio, o acesso continua até a expiração |
| Sem conversão de unidade | ADR-015 | Venda fracionada exige produto em unidade menor |
| Teste de carga não executado na AWS | Prazo; troca de banco e de conta da AWS | Sem medida de desempenho com muitos usuários no ambiente real |
| `outbox`, `processed_events` e `idempotency_keys` sem limpeza | Não implementada | As tabelas crescem com o uso; as chaves de idempotência só deixam de valer depois de 24 h |
| Sem trava por grupo econômico | DG-54 | O conflito de interesse compara só a empresa, não o grupo |
| Sem notificação ativa | Fora da v1 | O fornecedor precisa consultar a sugestão |

---

## 16. Divergências entre o planejado e o implementado

| Planejado | Implementado | Motivo |
|---|---|---|
| Modo `LEILAO_REVERSO` como evento programado | Vitrine pelo menor preço, sem evento | Definição do professor (PROF-06) |
| O Mercado formar os pares automaticamente | O comprador escolhe a oferta | DG-30 e alinhamento com Negociação |
| Duração fixa do leilão | Escolhida pelo fornecedor, 24 h por padrão | PROF-13 |
| Quantidades decimais e IDs em texto | Inteiras e UUID | Modelo do BDSD (DG-71) |
| Schema criado pelo Alembic do serviço na AWS | Schema criado pela migration 011 do BDSD | O RDS só muda pelas migrations do grupo de Banco |
| `public.mercado` como tabela do Mercado | Não entrou; branch `feat/mercado-public` sem merge | Decisão do grupo de Banco (BDSD#12) |
| Validação operacional na AWS com fluxo completo | Feita em 10/12 pela API e em 14/12 pelo portal: venda direta e leilão até o pedido (seção 13.3) | Atrasou até os usuários e os dados dos parceiros chegarem à AWS nova |

---

## 17. Pendências com outros grupos

| Grupo | Pendência | Efeito | Onde |
|---|---|---|---|
| Banco de Dados | Migration que enxuga o schema `mercado`, revisada coluna por coluna, quando o serviço passar a usar o `public` | Dados de produto, oferta e demanda repetidos até lá | BDSD#12 (fechada em 09/12) |
| Fornecimento | Corrigir a documentação que atribui ao Mercado a gravação de `public.fornecimento` | Responsabilidade descrita errada | `docs/banco/README.md` do Sistema-MicServ-SD |
| UX | "Preço inicial" do detalhe do leilão com "/ kg", sendo o valor do lote inteiro; dica de quantidade do aceite com 2 casas decimais, sendo que a API aceita só inteiros | Só exibição; a API recusa a quantidade decimal com 422 | Portal `portal-b2b-UI-UX`, `pages.js` |
| Produtos | Cadastrar pela API, com unidade do contrato, os produtos gravados direto no banco | Sem o `produto_cadastrado`, o Mercado não conhece esses produtos | F-27 do QA |
| QA | Reteste da ESP na versão atual e das issues #61 e #62, respondidas em 10/12 | A aprovação formal usa a v0.14; nos relatórios diários, o grupo passou nas 27 verificações feitas na AWS em 10/12 | INT-MRC-09 |

Resolvidas desde 07/12: usuários e empresas na AWS (Identity-Service#40 e issue #55 fechadas; logins de comprador e vendedor funcionando em 10/12); `INSERT` em `fornecimentos.fornecimento_oferta` para a Negociação (migração 019 do BDSD, 10/12); Mercado fora dos consumidores de `lance_realizado` (02/12) e endereço HTTPS oficial (`portal-b2b.printf-pedro.com.br`, 10/12); telas do Mercado na API real (commit `0caf4f5` do portal, 11/12); campos das telas do Mercado, 422 do Pedidos no proxy e aceite em minutos pela tela (UI-UX#35, commit `e161846` do portal, 14/12).

---

## 18. Referências

- ESP-MRC-001 v0.23: [`docs/mercado/requisitos.md`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/docs/mercado/requisitos.md)
- Contratos de eventos: [`docs/mercado/contratos/`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/tree/main/docs/mercado/contratos)
- README do serviço: [`services/mercado-service/README.md`](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/blob/main/services/mercado-service/README.md)
- Especificações parceiras: ESP-NEG-001 (Negociação), ESP-PED-001 (Pedidos), ESP-FRN-001 e ESP-PRD-001 (Fornecimento e Produtos)
- Modelo de banco: <https://github.com/zzMaverick/BDSD> (migrations 008 e 011; issue #12)
- Kit de infraestrutura: <https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra> (`CONTRACTS.md`)
- RFC 7807 (Problem Details for HTTP APIs) e RFC 7519 (JSON Web Token)
- C. Richardson, padrões *Transactional Outbox* e *Database per Service*, microservices.io
- M. Nygard, *Documenting Architecture Decisions* (2011)

---

## Glossário

| Termo | Significado |
|---|---|
| Balanço | Oferta total × demanda total de um produto, com a situação |
| Disponível livre | Disponível da oferta menos o que está em lote em formação |
| Saldo negociável | Saldo da demanda menos o que está em direta aberta |
| Oferta apta | Oferta que pode atender a demanda escolhida pelo comprador |
| Sugestão de leilão | Convite aos fornecedores quando a demanda excede a oferta; é a janela de formação do lote |
| Janela de adesão | Tempo, contado do primeiro aceite, para outros fornecedores entrarem no lote |
| T1 e T2 | Fechamento do lote e início do leilão (T1); fim do leilão (T2 = T1 + duração) |
| Participação | Fração do valor do lote que cabe a cada item |
| Outbox | Tabela onde o evento é gravado junto com a mudança, para ser publicado depois |
| Fila de erros (DLT) | Tópico `mercado.dlt`, para onde vão as mensagens que o serviço não conseguiu processar |
| BDSD | Repositório do grupo de Banco de Dados com o modelo único do banco |

---

## Histórico de revisões

| Versão da ESP | Data | Mudança |
|---|---|---|
| 0.1 a 0.2 | 12 e 16/11/2026 | Criação; respostas do professor (PROF-01 a PROF-12) |
| 0.3 a 0.5 | 18 e 19/11/2026 | Formato ERS-LLM; decisões DG-01 a DG-54; alinhamento com Negociação e Pedidos |
| 0.6 a 0.9 | 22 a 25/11/2026 | IDs de negócio, contratos fechados com os parceiros, compra imediata, decisões da implementação |
| 0.10 a 0.11 | 26/11/2026 | Duas revisões independentes do código (DG-67 a DG-69) |
| 0.12 a 0.13 | 27/11/2026 | Duração do leilão pelo fornecedor (PROF-13); deploy no kit |
| 0.14 a 0.16 | 30/11 a 02/12/2026 | Gate G1 do QA; observabilidade; pendências com Infra e Banco |
| 0.17 a 0.19 | 05/12/2026 | Kafka seguro; quantidades inteiras e UUID; leitura opcional do `public` |
| 0.20 | 06/12/2026 | Deploy com Trivy e *rolling update* |
| 0.21 | 10/12/2026 | Mensagens de 404/422 e nota de propagação por evento (issue #62 do QA) |
| 0.22 | 12/12/2026 | Situação atualizada: fluxo completo na AWS (venda direta e leilão), leitura do `public` desligada (DG-72) e dependências com Infra, Banco e UX fechadas |
| 0.23 | 13/12/2026 | Duração do leilão em minutos para demonstração, só com um fornecedor elegível (DG-73, ADR-008) |
| 0.23 | 14/12/2026 | Versão final do relatório: fluxo completo pelo portal (seção 13.3), telas do portal corrigidas (UI-UX#35) e limitações e pendências atualizadas |

| Commit | Data | Mudança no código |
|---|---|---|
| `809d4c4` | 18/11 | Especificação e contratos |
| `7b8b93a` e `a80ec78` | 25 e 26/11 | Serviço completo: domínio, HTTP, PostgreSQL, Kafka com outbox e DLT, Docker e demonstração |
| `3cef269` e `214c6e1` | 26/11 | Correções das revisões independentes |
| `5385dcf` | 27/11 | Duração do leilão escolhida pelo fornecedor |
| `a4f142b` | 28/11 | Deploy na AWS |
| `3fb68a6` | 02/12 | Testes e fluxo real antes do deploy |
| `9b9c6c6` | 05/12 | Kafka com `SASL_SSL` |
| `b902bb0` e `0ae4d8d` | 05/12 | Quantidades inteiras e UUID; leitura opcional do `public` |
| `b72f304` | 06/12 | Deploy com Trivy e *rolling update* |
| `86e2667` | 10/12 | Cliente HTTP para as telas do portal (`integracoes/ux/`) |
| `d006b70` | 10/12 | Mensagens de 404 e 422 que avisam da propagação por evento |
| `0c38e19` | 13/12 | Duração do leilão em minutos no aceite que fecha o lote (DG-73) |
