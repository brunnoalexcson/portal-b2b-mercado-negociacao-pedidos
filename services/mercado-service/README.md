# Mercado (Matching Engine) do Portal B2B

Implementação da [ESP-MRC-001 v0.21](../../docs/mercado/requisitos.md). O serviço lê produtos, ofertas e demandas do `public` do Banco, onde os donos gravam, guarda o seu estado na tabela `public.mercado` (DG-73), calcula o balanço por produto e define o modo de negociação. Quando o comprador pede, abre uma negociação direta; quando a demanda supera a oferta, forma um leilão em lote a partir da sugestão aceita pelos fornecedores. Publica `modo_negociacao_definido`, `leilao_iniciado` e `mercado.dlt`.

## Estrutura

- `app/dominio.py`: regras puras (aptidão, balanço, sugestão, lote, participação) e o serviço `Mercado`, que as aplica sobre as portas de `app/portas.py`.
- `app/contratos.py`: validação dos eventos consumidos e montagem dos publicados. `app/http.py`: rotas, JWT, RFC 7807, repetição com `Idempotency-Key` e métricas.
- `app/main.py`: `create_app`, `executar_prazos` e `criar_app_real`.
- `app/adaptadores/`: PostgreSQL (psycopg 3, pool ≤ 5; lê `public.produto`, `public.fornecimento`, `public.endereco` e `public.demanda` e grava só `public.mercado`), Kafka (publicação síncrona com `acks=all`, sem outbox; consumidor, DLT e SASL_SSL opcional), JWKS e telemetria (OpenTelemetry).
- `banco/001_mercado.sql`: a tabela `public.mercado`, o arquivo pedido na [BDSD#12](https://github.com/zzMaverick/BDSD/issues/12). `app/banco.py` (`python -m app.banco`) aplica esse arquivo fora da AWS, quando a tabela não existe.

## Docker no WSL 2 sem Docker Desktop

Os comandos abaixo foram validados com o Docker Engine instalado no Ubuntu do WSL 2, sem Docker Desktop, executados no PowerShell a partir da raiz do repositório. Nesse arranjo, o WSL desliga quando nenhum terminal dele está aberto, e os containers da demonstração param junto. Há duas formas de evitar isso:

- rodar cada sequência num único `wsl sh -c '...'`, como nos blocos abaixo, para que a subida, os testes e as consultas aconteçam na mesma sessão do WSL; ou
- deixar o app Ubuntu aberto durante toda a demonstração e usar `wsl docker ...` em comandos separados.

## Testes

A suíte de aceitação usa dublês das portas e roda sem infraestrutura. Os testes de schema leem `docs/mercado/contratos/` ou a pasta de `MERCADO_CONTRATOS_DIR`. Na imagem, a etapa `test` roda a suíte em Python 3.12 e exige essa pasta, passada como contexto adicional:

```powershell
wsl sh -c 'docker build --target test --build-context contratos=docs/mercado/contratos -t mercado-service:test services/mercado-service'
```

Resultado esperado: `241 passed, 24 skipped`. Os 4 testes de `tests/test_fluxo_real.py` e 20 dos 22 de `tests/test_bdsd.py` só rodam dentro da demonstração, que tem PostgreSQL.

## Demonstração local

Subir tudo, conferir a prontidão e rodar o fluxo real numa única sessão do WSL:

```powershell
wsl sh -c 'docker compose -f services/mercado-service/compose.demo.yml up -d --build gateway && docker compose -f services/mercado-service/compose.demo.yml ps -a && sleep 15 && curl -s -i http://localhost:18105/health/ready && curl -s -i http://localhost:18105/api/v1/mercado/produtos/p1/balanco && docker compose -f services/mercado-service/compose.demo.yml run --build --rm --no-deps teste'
```

Resultado esperado:
- `migrar` e `topicos` em `Exited (0)`; `db`, `broker`, `identity`, `app1`, `app2` e `gateway` em `Up` (o `migrar` imprime o que preparou no banco: baseline do BDSD, `public.mercado` e permissões);
- `/health/ready` com `200` e `{"status": "ready"}` (se ainda vier `503`, as réplicas estão terminando de subir: repita o `curl`);
- a rota sem token com `401`, `WWW-Authenticate: Bearer` e corpo `application/problem+json`;
- o serviço `teste` com `26 passed` (fluxo real e modelo do Banco).

Se algo falhar, os logs da migração e das réplicas:

```powershell
wsl sh -c 'docker compose -f services/mercado-service/compose.demo.yml logs --tail 80 migrar app1 app2'
```

Para parar mantendo os dados, ou para apagar tudo, inclusive os volumes:

```powershell
wsl sh -c 'docker compose -f services/mercado-service/compose.demo.yml stop'
```

```powershell
wsl sh -c 'docker compose -f services/mercado-service/compose.demo.yml down -v'
```

A demonstração sobe PostgreSQL 16, Redpanda com os 12 tópicos do §7.3 e do §7.4, o `migrar` (baseline do BDSD, `public.mercado` e as permissões da `svc_mercado`, como a Infra prepara o RDS; DG-73), um emissor de tokens de teste (`tests/demo_identity.py`), duas réplicas e um gateway Nginx em `http://localhost:18105`. O serviço `teste` grava no `public` e publica no Kafka o que os parceiros gravariam e publicariam, abre uma direta e um leilão pela API, e confere as linhas de `public.mercado`, os eventos publicados e a DLT. Um volume `pgdata` de antes da DG-73 funciona sem `down -v`: o `migrar` aplica o que falta. Credenciais e dados são exclusivos da demonstração. O emissor gera uma chave nova a cada subida: se reiniciar só o `identity`, reinicie também `app1` e `app2`, que guardam o JWKS em cache por 1 h.

## Roteiro da apresentação

Antes de começar, abra o app Ubuntu e deixe-o aberto até o fim: com o WSL desligado, os containers param. O `/docs` fica em `http://localhost:18105/docs` e o Redpanda Console em `http://localhost:18080`. A página do `/docs` carrega o Swagger UI da internet.

Nas réplicas da demonstração, o Uvicorn usa a fábrica `demo/app_demo.py`. Ela chama o mesmo `criar_app_real` da imagem e só declara o esquema Bearer no OpenAPI, para o botão **Authorize** aparecer. A autenticação continua sendo a do §7.1.

**1. Subir a demo** (banco, Redpanda, tópicos, preparação do banco, emissor de tokens, duas réplicas, gateway e Console):

```powershell
wsl sh -c 'docker compose -f services/mercado-service/compose.demo.yml up -d --build gateway console && sleep 15 && curl -s http://localhost:18105/health/ready'
```

Esperado: `{"status": "ready"}`. Se vier o erro 503, as réplicas ainda estão subindo: repita o comando.

**2. Popular o cenário:**

```powershell
wsl sh -c 'docker compose -f services/mercado-service/compose.demo.yml run --build --rm --no-deps popular'
```

O script grava no `public` (como Identity, Produtos, Fornecimento e Demanda gravam) 4 empresas com endereço, 1 produto, a oferta X (8.00 × 60, Rio Verde), a oferta Y (7.50 × 40, Jataí), a demanda A (50, máximo 9.00, Anápolis) e a demanda B (80, Goiânia), e publica no Kafka os eventos desses serviços. O balanço fica com oferta 100 contra demanda 130 e a sugestão de leilão abre. Ao final, ele imprime os IDs, todos UUID (DG-71) com os mesmos 12 últimos dígitos, novos a cada execução, os corpos prontos dos passos 7 e 9 e um token de 2 h para Comprador A, Comprador B, Fornecedor X e Fornecedor Y. Deixe essa saída aberta para copiar.

**3. Authorize no `/docs`:** clique em **Authorize**, cole o token do **Comprador A** (só o token, sem a palavra `Bearer`) e confirme. Para trocar de empresa nos passos seguintes, clique em **Authorize** → **Logout** e cole o outro token.

**4. Balanço do produto** (Comprador A): `GET /api/v1/mercado/produtos/{produtoId}/balanco` com o ID do produto. Mostre `ofertaTotal` 100, `demandaTotal` 130, `situacao` `DEMANDA_EXCEDENTE`, `excessoDemanda` 30 e o `sugestaoId`. As quantidades saem como inteiros (DG-71). O balanço mostra só totais, sem identificar demandas nem compradores.

**5. Vitrine** (Comprador A): `GET /api/v1/mercado/produtos/{produtoId}/ofertas` com `demandaId` = demanda A. Mostre a ordem pelo menor preço (oferta Y a 7.50, depois oferta X a 8.00) e `apta` = `true` nas duas, porque as duas estão abaixo do preço máximo de 9.00.

**6. Sugestão de leilão** (troque para o **Fornecedor X**): `GET /api/v1/mercado/sugestoes-leilao`. Mostre a sugestão `ABERTA` com `excessoDemanda` 30, `fornecedoresNoLote` 0 e `duracaoLeilaoHoras` 24 (o padrão; o primeiro fornecedor que aceitar pode escolher outra duração). Um comprador recebe `403 ACESSO_NEGADO` nessa rota.

**7. Direta com compra imediata** (troque para o **Comprador A**): `POST /api/v1/mercado/negociacoes` com o corpo "Direta" impresso pelo script (demanda A, oferta Y, 10, `compraImediata` `true`). Resposta `201` com `modo` `VENDA_DIRETA`, `compraImediata` `true`, `valorReferencia` 75.00 e o cabeçalho `Location`. A demanda total cai para 120 e a sugestão continua aberta.

**8. Evento no Console:** em **Topics** → `modo_negociacao_definido`, abra a mensagem mais recente. A chave é o `negociacaoId`, o `source` é `mercado-service`, e o payload traz `compraImediata` `true` e `demandas[0]` com o destino da demanda A (o endereço principal do Comprador A). Mostre também que os tópicos consumidos (`produto_cadastrado`, `fornecimento_criado`, `demanda_criada`) têm as mensagens publicadas pelo script.

**9. Aceites fechando o lote:**
- Com o **Fornecedor X**: `POST /api/v1/mercado/sugestoes-leilao/{sugestaoId}/aceites` com o corpo "Aceite (Fornecedor X)". Resposta `201` com `situacao` `EM_FORMACAO`, `quantidadeNoLote` 60, `janelaEncerraEm` uma hora depois e `duracaoLeilaoHoras` 48: o primeiro fornecedor escolheu um leilão de 48 h (sem o campo, vale o padrão de 24 h; DG-70).
- Com o **Fornecedor Y**: a mesma rota com o corpo "Aceite (Fornecedor Y)". Resposta `201` com `situacao` `CONVERTIDA` e o `negociacaoId` do leilão. Os dois fornecedores elegíveis estão no lote, por isso ele fecha na hora (RN-21).
- Opcional: `GET /api/v1/mercado/negociacoes/{negociacaoId}` mostra o leilão com `precoInicial` 780.00, `incrementoMinimo` 7.80 e as participações 0.6154 e 0.3846.

**10. Leilão no Console:** em `modo_negociacao_definido` aparece um segundo evento, com `modo` `LEILAO_DIRETO` e `demandas` vazio. Em `leilao_iniciado`, mostre `precoInicial` 780.00, `incrementoMinimo` 7.80, os dois itens com `participacao`, `iniciaEm` e `encerraEm` 48 h depois, a duração escolhida pelo Fornecedor X. Os dois eventos do leilão usam a mesma chave (`negociacaoId`).

Para repetir a apresentação, basta rodar o passo 2 de novo: cada execução cria um cenário com IDs próprios. Para encerrar, use o `stop` ou o `down -v` da seção anterior.

## Modelo do Banco (BDSD)

O serviço segue o banco único do [DR-BD-002](https://github.com/zzMaverick/BDSD) (DG-73): lê as tabelas do `public` que os outros serviços gravam e guarda o seu estado numa tabela só, `public.mercado` ([BDSD#12](https://github.com/zzMaverick/BDSD/issues/12), [`banco/001_mercado.sql`](banco/001_mercado.sql)).

| Dado | De onde vem |
|---|---|
| Produto (nome e unidade) | `public.produto`; unidade fora de `KG`, `TON`, `UN`, `CX`, `L` = produto desconhecido |
| Oferta | `public.fornecimento`: preço lido com 2 casas; disponível 0 quando `ativo` é falso |
| Demanda | `public.demanda` (só `UNICA`; o modelo `RECORRENTE` e as ocorrências ficam fora): `data_limite` vale até 23:59:59 UTC; `status` diferente de `ATIVA` = cancelada |
| Origem da oferta e destino da demanda | Endereço principal da empresa em `public.endereco`, como no Fornecimento; sem ele, `null` |
| Negociações, lote em formação, saldo da demanda | `public.mercado`: uma linha por oferta em cada negociação (`VENDA_DIRETA` com a demanda; `LEILAO_DIRETO`, uma por item) e no lote em formação (`status` `FORMACAO`) |

Saldo, situação da demanda, balanço e sugestão de leilão são calculados a cada operação a partir dessas tabelas, com o produto bloqueado entre as réplicas. Os eventos consumidos só avisam que algo mudou; por isso a ordem e a repetição deles não mudam o resultado, e não há `processed_events`. Sem tabela de outbox, a publicação é síncrona (`acks=all`) e acontece antes do commit: com o broker fora, a API responde 503 e nada é gravado. A `svc_mercado` precisa de `SELECT` em `public.produto`, `public.fornecimento`, `public.endereco` e `public.demanda` e de `SELECT`, `INSERT`, `UPDATE` e `DELETE` em `public.mercado`; o `/health/ready` confere isso.

O que muda para quem usa a API (detalhes na DG-73 da ESP): `situacaoDesde`, `encerradaEm` e o `desde` do contexto saem `null`; o `compraImediata` da direta só aparece na resposta da criação e no evento; o `sugestaoId` é o mesmo para o produto em todas as rodadas; com `Idempotency-Key`, a repetição devolve a direta ou o aceite já gravados, e outro corpo com a mesma chave cai em `NEGOCIACAO_JA_ABERTA` ou `ACEITE_JA_REGISTRADO` (sai `IDEMPOTENCIA_CONFLITO`).

Os testes de `tests/test_bdsd.py` criam bancos descartáveis com o `01_estrutura.sql` e o `02_carga_perfis.sql` do Banco (cópias em `tests/bdsd/`, conferidas pelo `SHA256SUMS.txt` do BDSD) e o `001_mercado.sql`, com um usuário que só lê o `public` e só grava `public.mercado`, e rodam cada cenário com o banco como está e com o ajuste da [BDSD#7](https://github.com/zzMaverick/BDSD/issues/7). Precisam de `MERCADO_BDSD_ADMIN_URL`, que o serviço `teste` do `compose.demo.yml` já passa.

## Conectar ao kit

O [override](compose.mercado.yml) troca o build de `app1-mercado` e `app2-mercado` por este projeto e acrescenta `mercado-migrate`, que cria `public.mercado` se ela ainda não existe (o `pg-primary` do kit já carrega o baseline do BDSD e as permissões das roles `svc_*`); as réplicas só sobem depois dele. Informe `MERCADO_PROJECT_DIR` (caminho absoluto desta pasta), `MERCADO_DATABASE_URL` (role `svc_mercado`) e `MERCADO_MIGRATION_DATABASE_URL` (um usuário que cria tabelas no `public`, como o `portal_admin` do kit), com host `pg-primary` e banco `portal_b2b`. Senhas com caracteres especiais vão codificadas na URL (`!` → `%21`, `#` → `%23`). Os 12 tópicos do §7.3 e do §7.4 precisam existir no Redpanda: o `scripts/init_topics.sh` do kit cria todos desde 03/12 ([`edc553c`](https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra/commit/edc553c), INT-MRC-03 resolvida). Se faltar algum, `/health/ready` responde 503.

## Deploy na AWS (ambiente de integração do kit)

O workflow `.github/workflows/deploy-mercado.yml`, na raiz do repositório do grupo, segue o modelo atual do kit (`docs/templates/deploy-microservico.yml`, com o Trivy e o rolling update) e, num job anterior, roda os testes antes de publicar ([issue #47](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/47)): o build do serviço `teste` do [`compose.demo.yml`](compose.demo.yml), no alvo `test` do Dockerfile, roda a suíte, e o `run` executa o fluxo real (`tests/test_fluxo_real.py`) e os testes do modelo do Banco (`tests/test_bdsd.py`) com PostgreSQL, Redpanda, o Identity de demonstração e as duas réplicas atrás do gateway. Se algum teste falhar, nada é publicado. Com os testes verdes, o workflow constrói a imagem `runtime` a partir de `services/mercado-service`, varre a imagem com o Trivy (RNF-26 do kit: o deploy para se houver vulnerabilidade `CRITICAL` com correção disponível), envia ao ECR e faz o rolling update (RFI-15): publica na `app1`, espera o container responder no `/health` e só então publica na `app2`; se a `app1` falhar, a `app2` não é tocada. Roda a cada push na `main` que mexa nessa pasta. Para o Trivy não acusar falha já corrigida, o Dockerfile aplica as atualizações de segurança do sistema da imagem base (`apt-get upgrade`), como o Fornecimento e o Produtos. Também dá para rodar manualmente, em **Actions → Run workflow**. Das 00:00 às 09:50 (horário de Brasília), as EC2 e o RDS do kit ficam desligados pelo agendamento da Infra: um push nesse horário falha no passo do SSM, mesmo com os testes verdes.

O container lê as variáveis que o `docker-compose.aws.yml` do kit injeta: `DATABASE_URL`, `KAFKA_BOOTSTRAP_SERVERS`, `PORT`, as de segurança do Kafka (`KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_MECHANISM`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD` e `KAFKA_SSL_CAFILE`) e, para a observabilidade, `OTEL_SERVICE_NAME`, `OTEL_EXPORTER_OTLP_ENDPOINT` e `ENVIRONMENT`.

Observabilidade, como no guia do kit (`docs/GUIA-OBSERVABILIDADE-GRUPOS.md`): logs JSON no `stdout` com o `correlationId` da requisição ou do evento; `/metrics` com `http_requests_total` e `http_request_duration_seconds` por rota; spans OpenTelemetry exportados ao ADOT Collector, com o `traceparent` no cabeçalho das mensagens Kafka (nunca no envelope).

| Variável | Sem ela |
|---|---|
| `JWKS_URL` | Usa `http://usuarios-service:8101/.well-known/jwks.json` (Identity na rede interna da AWS) |
| `MIGRATION_DATABASE_URL` | O serviço não usa: o container não roda DDL. Na AWS, `public.mercado` vem de `migrations/001_mercado.sql` do BDSD, aplicado pela Infra ([issue #12 do BDSD](https://github.com/zzMaverick/BDSD/issues/12)) |
| `KAFKA_GROUP_ID` | `mercado-service-v1` |
| `KAFKA_SECURITY_PROTOCOL` | `PLAINTEXT`, como no ambiente local, no CI e na AWS antes do cluster seguro. Com `SASL_SSL` (cluster Redpanda com TLS e SCRAM do kit, RNF-20), o produtor e o consumidor usam as variáveis abaixo |
| `KAFKA_SASL_MECHANISM` | `SCRAM-SHA-256`. Só vale com `SASL_SSL` ou `SASL_PLAINTEXT` |
| `KAFKA_SASL_USERNAME` e `KAFKA_SASL_PASSWORD` | Obrigatórias com `SASL_SSL` ou `SASL_PLAINTEXT`: sem elas, o container não sobe. A senha não aparece em logs nem em mensagens de erro |
| `KAFKA_SSL_CAFILE` | Com `SSL` ou `SASL_SSL`, valida o broker pelos certificados do sistema. No kit, `/etc/portal-certs/ca.crt`, montado pelo `docker-compose.aws.yml`. Caminho ilegível ou certificado inválido impedem a subida |

O `/health/ready` responde 503 enquanto faltar algum dos 12 tópicos no Redpanda, enquanto `public.mercado` não existir no banco (até a migração da BDSD#12 entrar no BDSD) ou sem as permissões da `svc_mercado` nas cinco tabelas. O `demanda_cancelada`, último tópico que faltava no kit, entrou em 03/12 ([issue #9 do kit](https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra/issues/9)).
