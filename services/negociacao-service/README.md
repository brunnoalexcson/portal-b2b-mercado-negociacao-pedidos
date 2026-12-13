# Negociação e Leilão do Portal B2B

Implementação da [ESP-NEG-001](../../docs/negociacao/requisitos.md). Esta versão abre a negociação direta pelo `modo_negociacao_definido` do Mercado, pede a reserva ao Pedidos (`pedido_temporario_solicitado`) e registra a resposta (`pedido_atualizado`). A compra imediata fecha sozinha quando a reserva confirma, e a reserva recusada fecha a direta como `RECUSADO`. Pela API, com o token do Identity, as partes consultam as negociações e as propostas (API-04, API-05 e API-08), fazem contraproposta, aceitam e recusam (API-09 a API-11); sem resposta em 48 h, a direta vai a `EXPIRADO`. As escritas aceitam `Idempotency-Key`. O leilão é aberto pelo `leilao_iniciado`, pede uma reserva por oferta e libera os lances quando todas respondem, recalculando o lote se alguma oferta foi recusada, ou fecha `DESERTO` se nenhuma confirmou. Com o leilão aberto, os compradores dão lances pela API (API-07), cada um acima do melhor lance mais o incremento, e consultam os lances com o sigilo do comprador (API-06); cada lance aceito publica `lance_realizado`. Em `dataFim`, o agendador encerra o leilão: com lance, `ENCERRADO` para o autor do melhor lance, com o valor rateado entre as ofertas na proporção do `valorItem`; sem lance, ou com reserva ainda pendente, `DESERTO`. Mensagens repetidas não repetem efeito, e as inválidas vão para a `negociacao.dlt`.

## Estrutura

- `app/dominio.py`: regras da negociação direta (vez, prazo, teto da proposta, ações permitidas, visibilidade, alocação) e do leilão (recálculo do lote, participações, lance mínimo, conflito de interesse, sigilo, rateio do lance vencedor), idempotência das escritas e o serviço `Negociacoes`, que as aplica sobre as portas de `app/portas.py`.
- `app/contratos.py`: validação dos corpos HTTP e dos eventos consumidos e montagem dos publicados. `app/http.py`: rotas, JWT, RFC 7807, correlação e métricas. `app/documentacao.py`: textos, esquemas e exemplos do `/docs`.
- `app/main.py`: `create_app`, `executar_prazos` e `criar_app_real`.
- `app/adaptadores/`: PostgreSQL (psycopg 3, pool ≤ 5), Kafka (outbox, publicador, consumidor, DLT) e JWKS.
- Banco: segue a resposta do grupo de Banco na [zzMaverick/BDSD#13](https://github.com/zzMaverick/BDSD/issues/13). Cada negociação é uma linha em `public.processo_negociacao` e em `public.negociacao_detalhe`; lances e propostas ficam em `public.negociacao_lance` e `public.negociacao_proposta` ([`demo/006_negociacao.sql`](demo/006_negociacao.sql), cópia da migração do Banco). A oferta da venda direta e cada item do lote do leilão são linhas de `public.fornecimento` da negociação, cada uma ligada à oferta do Fornecimento em `fornecimentos.fornecimento_oferta` (migração `008_fornecimentos.sql` do Banco; a demo usa a cópia de `services/pedidos-service/migracoes/bdsd/migrations/`). Melhor lance, totais, preços e vez são calculados na leitura. O resto fica no schema `negociacao` ([`demo/negociacao_schema.sql`](demo/negociacao_schema.sql), aplicado pelo Banco na migração 014). O serviço não cria tabelas.
- `validacao/`: teste integrado com o kit de 26 a 29/11, no modelo antigo (schema `negociacao`), que fica como registro e não roda mais sem mudar o banco do kit; e a validação operacional (`validar-operacao.sh`, queda do Redpanda e do PostgreSQL e reinício das réplicas), que roda sobre o `compose.demo.yml` e foi repetida em 10/12 no modelo atual ([relatório](validacao/relatorio-operacional.md)).

## Testes

Execute na pasta `services/negociacao-service`. A etapa `test` da imagem roda a suíte em Python 3.12 e o build falha se algum teste falhar. Os contratos de `docs/negociacao/contratos` entram como contexto adicional:

```bash
docker build --target test --build-context contratos=../../docs/negociacao/contratos -t negociacao-teste .
```

O `tests/test_fluxo_real.py` só roda contra a demonstração (seção seguinte), com ela no ar:

```bash
docker compose -f compose.demo.yml run --build --rm --no-deps teste
```

## Demonstração local

Subir banco, Redpanda com os 7 tópicos, emissor de tokens de teste, duas réplicas, gateway e Redpanda Console:

```bash
docker compose -f compose.demo.yml up -d --build --wait gateway console
```

O `--wait` só termina quando as duas réplicas respondem `/health/ready`. Na primeira subida, o PostgreSQL carrega o script do Banco (`services/mercado-service/tests/bdsd/01_estrutura.sql`, o mesmo do repositório `zzMaverick/BDSD`), o `demo/006_negociacao.sql`, o `demo/negociacao_schema.sql`, a migração `008_fornecimentos.sql` do Banco (a cópia da pasta do Pedidos) e o `demo/init.sql`. Este cria a role `svc_negociacao` com permissão só nas tabelas que o serviço usa (no RDS, o Banco restringe cada serviço por RLS), o produto da demonstração, as empresas, as demandas e as ofertas fixas (o `produto_id`, as empresas, as demandas e as ofertas do vínculo têm FK). Os dados e as credenciais valem só para a demonstração. O emissor gera uma chave nova a cada subida: se reiniciar só o `identity`, reinicie também `app1` e `app2`, que guardam o JWKS em cache por 1 h.

- API e `/docs` em [localhost:18106/docs](http://localhost:18106/docs).
- Redpanda Console em [localhost:18086](http://localhost:18086).
- Emissor de tokens de teste em [localhost:18107/docs](http://localhost:18107/docs): `POST /token` para uma empresa e um escopo, e `GET /tokens` com os perfis prontos do `popular`. No ambiente real, o token vem do Identity-Service: `POST /api/v1/auth/login` e depois `POST /api/v1/auth/switch-context`, que escolhe a empresa e o escopo.
- Prontidão em [localhost:18106/health/ready](http://localhost:18106/health/ready) e métricas em [localhost:18106/metrics](http://localhost:18106/metrics).

Para parar mantendo os dados, ou para apagar tudo, inclusive os volumes:

```bash
docker compose -f compose.demo.yml stop
```

```bash
docker compose -f compose.demo.yml down -v
```

## Tela de teste

Uma página web para ver o serviço funcionando, no design do grupo de UX/UI. Só existe na demonstração.

```bash
docker compose -f compose.demo.yml up -d --build --wait portal console
```

Abra [localhost:18108](http://localhost:18108). Escolha o perfil no topo (Comprador A ou B, Fornecedor X das vendas diretas, Fornecedor A do leilão). Em **Controles do demo** ficam as ações dos outros serviços: o Mercado abrir uma negociação e o Pedidos responder a reserva.

- Servidor: `demo/portal.py`. Página: `demo/web/`.
- `demo/web/css/app.css` é cópia do `projeto-final` do repositório de UX/UI (revisão `dd56aa5`); os ajustes ficam em `portal.css`.
- Não há login: o servidor pede ao emissor de testes um token do perfil escolhido.

Imagens das telas: [`docs/negociacao/telas`](../../docs/negociacao/telas/README.md).

## Consultar e simular erros pelo Swagger

1. Suba a demo e rode o `popular` (passo 2 do roteiro abaixo).
2. Em [localhost:18107/docs](http://localhost:18107/docs), chame `GET /tokens`. As empresas são fixas (`demo/init.sql`); há tokens para:
   - Comprador A e Comprador B;
   - Fornecedor X, das diretas;
   - Fornecedor A e Fornecedor B, donos das ofertas do leilão;
   - Fornecedor A com escopo de compra, para o conflito de interesse;
   - transportadora, login sem contexto e token expirado, para os erros 403 e 401.
3. Abra [localhost:18106/docs](http://localhost:18106/docs), clique em **Authorize**, cole o token sem a palavra `Bearer` e confirme.
4. Em cada rota, use **Try it out** e depois **Execute**. Cada status de erro mostra um exemplo por código. Para trocar de perfil, volte em **Authorize**, clique em **Logout** e cole outro token.

## Apresentação em um comando

Sobe a demonstração, espera a prontidão e percorre o roteiro abaixo etapa por etapa, com pausa para conferir no Swagger e no Redpanda Console:

```bash
./demo/apresentar.sh
```

Para rodar do início ao fim sem pausa:

```bash
./demo/apresentar.sh --direto
```

O script cria as próprias negociações, com as mesmas empresas fixas do `popular`, e a última etapa espera cerca de 1 minuto pelo `dataFim` do leilão curto (o roteiro manual usa 3 minutos).

## Roteiro da apresentação

**1. Subir a demo** com o comando da seção anterior.

**2. Abrir as negociações diretas.** O script `popular` faz o papel do Mercado: publica dois `modo_negociacao_definido`, uma direta comum e uma compra imediata, e espera as duas aparecerem na API.

```bash
docker compose -f compose.demo.yml run --build --rm --no-deps popular
```

Ele imprime os dois `negociacaoId` e um token de 2 h para o Comprador A, o Fornecedor X e o Comprador B, que não participa. Deixe essa saída aberta para copiar. Os mesmos tokens, e os perfis da transportadora, sem contexto e expirado, saem de `GET /tokens` no emissor.

**3. Evento no Console:** em **Topics** → `pedido_temporario_solicitado`, há uma mensagem por negociação, com a chave igual ao `negociacaoId`, `tipo` `VENDA_DIRETA` e o preço da oferta.

**4. Authorize no `/docs`:** clique em **Authorize**, cole o token do Comprador A (sem a palavra `Bearer`) e confirme.

**5. Consultar a direta comum** (Comprador A): `GET /api/v1/negociacoes/{negociacaoId}` mostra `status` `ABERTO`, `vez` `BUYER`, `reservaSituacao` `PENDENTE` e `acoesPermitidas` `["PROPOR", "RECUSAR"]`. `GET /api/v1/negociacoes/{negociacaoId}/propostas` mostra a proposta 1 do fornecedor, pelo preço da oferta. Com o token do Comprador B, a mesma rota responde `404 NEGOCIACAO_NAO_ENCONTRADA`.

**6. Contraproposta do comprador** (Comprador A): `POST /api/v1/negociacoes/{negociacaoId}/propostas` com `{"precoUnitario": 125.00}` e `Idempotency-Key` `demo-1` responde 201 com a proposta 2. O detalhe passa a mostrar `precoAtual` 125.00, `vez` `SUPPLIER` e `expiraEm` renovado para 48 h depois. Para mostrar as regras:

- antes dela, `{"precoUnitario": 130.01}` responde `422 PROPOSTA_ACIMA_DA_OFERTA`: nenhuma parte propõe acima do preço da oferta;
- reenviar o mesmo corpo com `demo-1` devolve a mesma proposta, sem criar outra; com `{"precoUnitario": 124.00}` e `demo-1`, a resposta é `409 IDEMPOTENCIA_CONFLITO`;
- sem chave, uma nova proposta do Comprador A responde `409 FORA_DA_VEZ`.

**7. Aceite antes da reserva:** com o token do Fornecedor X (Authorize de novo), `POST /api/v1/negociacoes/{negociacaoId}/aceitar` responde `409 RESERVA_PENDENTE`.

**8. Confirmar a reserva da direta comum.** O script faz o papel do Pedidos: lê o `pedido_temporario_solicitado` da negociação e responde com `pedido_atualizado` `CONFIRMADA`.

```bash
docker compose -f compose.demo.yml run --rm --no-deps popular python demo/popular.py confirmar <negociacaoId>
```

Consultando de novo, `reservaSituacao` fica `CONFIRMADA` e as `acoesPermitidas` do fornecedor ficam `["PROPOR", "ACEITAR", "RECUSAR"]`.

**9. Aceite do fornecedor** (Fornecedor X): `POST /api/v1/negociacoes/{negociacaoId}/aceitar`, sem corpo, responde 200 com `status` `ENCERRADO`, `encerradoEm` preenchido e `acoesPermitidas` vazio. Um segundo aceite responde `409 NEGOCIACAO_ENCERRADA`.

**10. Evento no Console:** em **Topics** → `negociacao_fechada`, a mensagem com a chave da negociação traz `status` `ENCERRADO`, o `compradorId` e uma alocação com o `pedidoId` da reserva, 10.00 × 125.00 = 1250.00.

**11. Compra imediata:** qualquer contraproposta, aceite ou recusa na outra negociação responde `409 COMPRA_IMEDIATA`. Confirme a reserva dela com o comando do passo 8 e o outro `negociacaoId`: ela fecha sozinha como `ENCERRADO` e o Console mostra o `negociacao_fechada` com 10.00 × 130.00 = 1300.00.

**12. Recusa e prazo:** abra outro cenário (passo 2). `POST .../recusar` de qualquer participante, mesmo fora da vez, fecha a direta como `RECUSADO`, e o `negociacao_fechada` sai sem alocações; `recusar` no lugar de `confirmar` no passo 8 tem o mesmo efeito pela reserva. A direta sem resposta por 48 h vai a `EXPIRADO` pelo agendador, com o `correlationId` da abertura.

**13. DLT:** mensagem que não segue o contrato vai para a `negociacao.dlt`, com o motivo em `detalhe`:

```bash
echo '{"eventId": "E-62", "payload": {}}' | docker compose -f compose.demo.yml exec -T broker rpk topic produce modo_negociacao_definido -k demo
```

**14. Abrir o leilão.** O script faz o papel do Mercado e publica um `leilao_iniciado` com 2 ofertas: A (5.00 × 120.00 = 600.00, participação 0.2353) e B (15.00 × 130.00 = 1950.00, participação 0.7647), preço inicial 2550.00 e incremento 25.50.

```bash
docker compose -f compose.demo.yml run --rm --no-deps popular python demo/popular.py leilao
```

Ele imprime o `negociacaoId`, os dois `fornecimentoId` e tokens do Comprador A, do Comprador B, do Fornecedor A (dono da oferta A, com escopo `SUPPLIER` e também `BUYER`) e do Fornecedor X (fora do leilão). `GET /api/v1/negociacoes/{negociacaoId}` mostra `status` `AGUARDANDO_RESERVAS`, as duas ofertas `PENDENTE` e `acoesPermitidas` vazio. No Console, `pedido_temporario_solicitado` tem uma mensagem por oferta, com `tipo` `LEILAO`, na ordem das ofertas.

**15. Confirmar uma oferta e recusar a outra**, como o Pedidos:

```bash
docker compose -f compose.demo.yml run --rm --no-deps popular python demo/popular.py confirmar <negociacaoId> <fornecimentoId da oferta A>
docker compose -f compose.demo.yml run --rm --no-deps popular python demo/popular.py recusar <negociacaoId> <fornecimentoId da oferta B>
```

Depois da primeira, o leilão continua `AGUARDANDO_RESERVAS`. Depois da segunda, fica `ABERTO` com o lote recalculado sem a oferta B: `quantidadeTotal` 5.00, `precoInicial` 600.00, `incrementoMinimo` 6.00 (1% de 600.00) e a oferta A com participação 1.0000; a oferta B continua na lista como `RECUSADA`. O Comprador A vê `acoesPermitidas` `["DAR_LANCE"]`; o Fornecedor A e o Fornecedor X, `[]`.

**16. Lances** em `POST /api/v1/negociacoes/{negociacaoId}/lances`, com o lote do passo 15 (preço inicial 600.00, incremento 6.00). O lance é o valor total pelo lote:

- Comprador A, `{"valor": 599.99}` → `422 LANCE_INSUFICIENTE`: o primeiro lance precisa chegar ao preço inicial;
- Comprador A, `{"valor": 600.00, "demandaId": "demanda-a"}` com `Idempotency-Key` `lance-1` → 201 com `sequencia` 1 e o `compradorId` do Comprador A, sem o `demandaId`. Reenviar o mesmo corpo com `lance-1` devolve o mesmo lance, sem criar outro; com `{"valor": 700.00}` e `lance-1`, `409 IDEMPOTENCIA_CONFLITO`;
- Comprador B, `{"valor": 605.99}` → `422 LANCE_INSUFICIENTE`: com lances, o mínimo é o melhor lance mais o incremento (606.00); `{"valor": 606.00}` → 201 com `sequencia` 2;
- Fornecedor A com o token `BUYER`, `{"valor": 700.00}` → `403 CONFLITO_DE_INTERESSE`: quem fornece no leilão não dá lance nele, com a oferta em qualquer situação; com o token `SUPPLIER` de qualquer fornecedor, `403 ACESSO_NEGADO`.

**17. Evento e sigilo:** no Console, **Topics** → `lance_realizado` tem uma mensagem por lance aceito, com a chave igual ao `negociacaoId` e o `compradorId` sem máscara. Em `GET /api/v1/negociacoes/{negociacaoId}/lances`, o Comprador A vê o próprio `compradorId` no lance 1 e `OCULTO` no lance 2; o Comprador B, o contrário; o Fornecedor A vê os dois. No detalhe (`GET /api/v1/negociacoes/{negociacaoId}`), `melhorLance` é o lance 2, com o mesmo sigilo, e `totalLances` é 2. Os valores nunca são ocultados.

**18. Leilão deserto:** abra outro leilão (passo 14) e recuse as duas ofertas. O leilão fica `DESERTO`, com `encerradoEm`, e o Console mostra um `negociacao_fechada` com `status` `DESERTO` e `alocacoes` vazio.

**19. Leilão curto até o encerramento.** Com um número de minutos, o script abre o mesmo leilão com `dataFim` nesse prazo (aqui, 3 minutos) e imprime o `dataFim`:

```bash
docker compose -f compose.demo.yml run --rm --no-deps popular python demo/popular.py leilao 3
```

Confirme as duas ofertas (comandos do passo 15, com `confirmar` nas duas). O leilão fica `ABERTO` com o lote inteiro: preço inicial 2550.00 e incremento 25.50. Dê dois lances antes do `dataFim`: Comprador A com `{"valor": 2550.00}` e Comprador B com `{"valor": 2600.00, "demandaId": "demanda-b"}`.

**20. Encerramento em `dataFim`.** Espere o `dataFim` impresso: as duas réplicas rodam o agendador a cada segundo, mas só uma encerra o leilão. `GET /api/v1/negociacoes/{negociacaoId}` (Comprador B) mostra `status` `ENCERRADO`, `compradorId` do Comprador B, `encerradoEm` e `acoesPermitidas` vazio; um novo lance responde `409 LEILAO_NAO_ABERTO`. No Console, **Topics** → `negociacao_fechada` tem uma única mensagem com a chave do leilão, `status` `ENCERRADO`, o `compradorId`, `demandaId` `demanda-b` e as alocações do rateio, na proporção do `valorItem` (600.00 e 1950.00 de 2550.00), somando o lance vencedor:

- oferta A: 5.00, `valorUnitario` 122.35, `valorTotal` 611.76;
- oferta B: 15.00, `valorUnitario` 132.55, `valorTotal` 1988.24.

O mesmo leilão curto sem nenhum lance, ou com uma oferta sem resposta da reserva, fica `DESERTO` em `dataFim`, e o `negociacao_fechada` sai sem alocações. A reserva que chega depois disso é ignorada.

## Conectar ao kit da turma

O [override do Compose](compose.negociacao.yml) troca o build de `app1-negociacao` e `app2-negociacao` por este projeto. Informe `NEGOCIACAO_PROJECT_DIR` (caminho absoluto desta pasta) e `NEGOCIACAO_DATABASE_URL` (role `svc_negociacao`), como em [.env.example](.env.example). O banco do kit precisa ter as tabelas do `public` descritas em Estrutura; até lá, `/health/ready` responde 503. O tópico `pedido_temporario_solicitado` ainda precisa ser criado no kit (issue #3 do kit, aberta pelo Pedidos).

## Deploy na AWS (ambiente de integração do kit)

O workflow `.github/workflows/deploy-negociacao.yml`, na raiz do repositório do grupo, segue o modelo do kit, como o do Pedidos. Ele roda os testes, constrói a imagem `runtime` a partir de `services/negociacao-service`, varre a imagem com o Trivy e publica primeiro na `app1` e depois na `app2`, a cada push na `main` que mexa nessa pasta ou em `docs/negociacao/contratos`. Também dá para rodar manualmente, em **Actions → Run workflow**.

O container lê as variáveis que o `docker-compose.aws.yml` do kit injeta: `DATABASE_URL`, `KAFKA_BOOTSTRAP_SERVERS`, `PORT` e as cinco de segurança do Kafka (`KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_MECHANISM`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD` e `KAFKA_SSL_CAFILE`).

| Variável | Sem ela |
|---|---|
| `JWKS_URL` | Usa `http://usuarios-service:8101/.well-known/jwks.json` (Identity na rede interna da AWS) |
| `KAFKA_GROUP_ID` | `negociacao-service-v1` |
| `KAFKA_SECURITY_PROTOCOL` | `PLAINTEXT` (demo e CI). No cluster seguro da Infra, use `SASL_SSL` |
| `KAFKA_SASL_MECHANISM` | `SCRAM-SHA-256` (usada com `SASL_SSL` ou `SASL_PLAINTEXT`) |
| `KAFKA_SASL_USERNAME` | Obrigatória com `SASL_SSL` ou `SASL_PLAINTEXT`; sem ela, o container não sobe |
| `KAFKA_SASL_PASSWORD` | Obrigatória com `SASL_SSL` ou `SASL_PLAINTEXT`; sem ela, o container não sobe (não aparece em logs nem em mensagens de erro) |
| `KAFKA_SSL_CAFILE` | Sem ela, com `SSL` ou `SASL_SSL`, usa os certificados do sistema; no kit, `/etc/portal-certs/ca.crt` |

O container não cria tabelas: quem as cria no RDS é o grupo de Banco. Enquanto alguma das 11 tabelas não existe, ou o usuário não tem acesso a ela, `/health/ready` responde 503.
