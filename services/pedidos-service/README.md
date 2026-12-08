# Pedidos do Portal B2B

Implementação da [ESP-PED-001 v2.4](../../docs/pedidos/requisitos.md). Para cada oferta de uma negociação aberta, o serviço cria um pedido temporário, sem comprador, e acompanha a reserva no Fornecimento. No fechamento, conclui a venda dos pedidos alocados e cancela os demais. Depois, o comprador informa o destino, e os eventos da Logística levam o pedido até `ENTREGUE`.

A API de listagem inclui `produtoNome`, preservando o nome gravado no pedido. O [guia para UX](../../docs/pedidos/integracao/ux.md) descreve o contrato, o token real, os nomes das empresas e a apresentação separada do frete.

| Item | Onde |
|---|---|
| Portas (`EventBus`, `Clock`, `PedidosRepositorio`, `ChavesPublicas`) | `app/portas.py` |
| `create_app`, `reconciliar` e `criar_app_real` | `app/main.py` |
| Regras de cada tópico e da API-07 | `app/servico.py` e `app/dominio.py` |
| Validação de eventos e montagem das saídas | `app/contratos.py` |
| Rotas, JWT e erros RFC 7807 | `app/http.py` |
| Postgres, Kafka (outbox, consumidor e DLT) e JWKS | `app/adaptadores/` |
| Cópia do banco do BDSD para demo e CI (baseline e migrations 005, 008, 009 e 012) | `migracoes/bdsd/` |

## Testes de aceitação

A suíte roda em memória, com dublês das portas, e cobre os 39 critérios de aceitação da ESP.

```powershell
python -m pip install -r requirements.txt -r requirements-test.txt
python -m pytest -q
```

## Apresentação em um comando

Com o Docker Desktop aberto, no `cmd` ou no PowerShell, rode na pasta do serviço:

```powershell
.\apresentar
```

O roteiro sobe a stack e percorre o ciclo do pedido em 9 etapas, com uma pausa em cada uma:

1. ambiente;
2. projeções;
3. pedido temporário;
4. reserva;
5. fechamento;
6. destino;
7. frete;
8. entrega;
9. segurança e DLT.

Ele publica no Kafka os eventos de teste dos parceiros (PROF-05) e mostra pela API o efeito de cada um. Opções:

- `-SemPausa`: roda direto;
- `-Reiniciar`: apaga os dados antes de começar.

Se o Docker Desktop fechar ao abrir com "An unexpected error occurred", rode `.\consertar-docker`. Esse erro costuma aparecer depois de reiniciar o Windows e vem de um socket antigo que o Docker não consegue apagar sozinho. O script move as pastas desse socket e abre o Docker de novo.

## Simulador com menu

Para escolher caso a caso o que acontece, rode na pasta do serviço:

```powershell
.\simular
```

Cada opção do menu publica o evento que o parceiro publicaria e mostra na hora os pedidos e a auditoria. As opções são:

- abrir leilão ou venda direta;
- confirmar ou recusar a reserva;
- encerrar com vencedor;
- leilão deserto;
- fechamento incompatível;
- destino;
- frete, troca de transportadora e frete indisponível;
- entrega;
- histórico;
- quem vê o quê;
- evento inválido e DLT;
- derrubar e religar a réplica `app1`, para mostrar que a `app2` segue sozinha.

Para ensaiar sem digitar, passe a sequência de respostas com `-Passos`, por exemplo `.\simular -Passos "1,3,T,5"`. Use `-` para aceitar o valor padrão.

## Consultar e simular erros pelo Swagger

1. Pegue um token pronto em [localhost:18100/tokens](http://localhost:18100/tokens). Há tokens para:
   - comprador;
   - fornecedor F1;
   - outro comprador;
   - transportadora;
   - login sem contexto;
   - suporte;
   - token expirado.
2. Abra [localhost:18107/docs](http://localhost:18107/docs), clique em **Authorize**, cole o token e confirme.
3. Em cada rota, use **Try it out** e depois **Execute**. Para trocar de perfil, volte em **Authorize**, clique em **Logout** e cole outro token.

## Rodar no Docker

Execute na pasta do serviço, com o Docker Desktop iniciado.

```powershell
docker compose -f compose.demo.yml up -d --build gateway console
```

O Compose sobe:

- PostgreSQL 17, montado na primeira subida pelo baseline e pelas migrations do BDSD (`migracoes/bdsd`) e por `demo/dados.sql` (empresas, endereços e produto);
- Redpanda, com os 14 tópicos;
- um emissor de JWT de teste;
- duas réplicas de Pedidos;
- o gateway Nginx em [localhost:18107](http://localhost:18107/docs);
- o Redpanda Console em [localhost:18091](http://localhost:18091), para ver as mensagens de cada tópico;
- o PostgreSQL em `localhost:15433` (banco `portal_b2b`, usuário `demo_admin`, senha `pedidos_demo_admin`), para abrir no DBeaver ou no pgAdmin.

Os dados e as credenciais valem só para a demonstração.

Para semear uma negociação com os eventos de teste dos parceiros (PROF-05), rode o comando abaixo. Ele grava a negociação e as três ofertas no `public`, como Negociação e Mercado fariam, leva P1 e P2 a `VENDA_CONCLUIDA` e P3 a `CANCELADO`, e imprime os IDs e um token de comprador.

```powershell
docker compose -f compose.demo.yml run --build --rm semear
```

Para testar o fluxo inteiro (temporário, reserva, fechamento, destino, frete, entrega e DLT) pelo gateway:

```powershell
docker compose -f compose.demo.yml run --build --rm teste
```

Rotas da API:

- `GET /api/v1/pedidos`;
- `GET /api/v1/pedidos/{id}`;
- `GET /api/v1/pedidos/{id}/historico`;
- `PUT /api/v1/pedidos/{id}/destino`;
- `/health`, `/health/ready` e `/metrics`.

Para parar o ambiente, use `docker compose -f compose.demo.yml stop`. Para apagar os dados, use `down -v`. O volume do banco se chama `pgdata-bdsd`; o `pgdata` antigo, do schema anterior ao BDSD, pode ser apagado.

## Conectar ao kit da turma

O [override do Compose](compose.pedidos.yml) aponta `app1-pedidos` e `app2-pedidos` para este projeto. Use as variáveis de [.env.example](.env.example) e a role de aplicação `svc_pedidos`. O serviço não cria tabelas: o schema vem das migrations do BDSD.

## Deploy na AWS (ambiente de integração do kit)

O workflow [`.github/workflows/deploy-pedidos.yml`](../../.github/workflows/deploy-pedidos.yml), na raiz do repositório do grupo, é a versão de Pedidos do template atual da Infra. Ele mantém os testes do cliente UX e do fluxo PostgreSQL + Redpanda antes de acessar a AWS, faz a varredura Trivy e publica sequencialmente em `app1` e `app2`, abortando se a primeira réplica não ficar saudável. O workflow roda na `main` quando os contratos compartilhados, a documentação de Pedidos, o serviço ou o próprio workflow mudam; também pode ser iniciado em **Actions → Run workflow**.

O container lê as variáveis que o `docker-compose.aws.yml` do kit injeta, incluindo `DATABASE_URL`, `KAFKA_BOOTSTRAP_SERVERS`, `OTEL_SERVICE_NAME`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_PROTOCOL` e `ENVIRONMENT`. O serviço expõe métricas Prometheus padronizadas em `/metrics` e envia traces ao ADOT Collector por OTLP. Em ambiente local, a ausência de `OTEL_EXPORTER_OTLP_ENDPOINT` desativa só a exportação.

| Variável | Sem ela |
|---|---|
| `JWKS_URL` | Usa `http://usuarios-service:8101/.well-known/jwks.json` (rede interna da AWS) |
| `KAFKA_GROUP_ID` | `pedidos-service-v1` |
| `KAFKA_SECURITY_PROTOCOL` | `PLAINTEXT` no demo e no CI. Use `SASL_SSL` no Redpanda seguro da Infra. |
| `KAFKA_SASL_MECHANISM` | `SCRAM-SHA-256` quando SASL estiver habilitado. |
| `KAFKA_SASL_USERNAME` e `KAFKA_SASL_PASSWORD` | Credenciais fornecidas pela Infra, obrigatórias com SASL. |
| `KAFKA_SSL_CAFILE` | CA do broker. Na AWS, o kit monta `/etc/portal-certs/ca.crt`. |

O `/health/ready` exige as migrations `005_pedidos`, `009_pedido_temporario` e `012_produto_detalhe` do BDSD aplicadas, os grants de `svc_pedidos` e os 14 tópicos do Pedidos criados no broker. O workflow executa a suíte em PostgreSQL e Redpanda antes de publicar a imagem.

## Modelo de dados do BDSD

O schema é o do [BDSD](https://github.com/zzMaverick/BDSD) (baseline DR-BD-002 e migrations `005_pedidos`, `009_pedido_temporario` e `012_produto_detalhe`). O Pedidos não tem migração própria.

| Dado | Onde fica |
|---|---|
| Pedido com a negociação aberta (sem comprador) | `pedidos.pedido_temporario` |
| Pedido vendido | `public.pedido`, com o mesmo id do temporário, que é apagado na venda |
| Status corrente | `public.pedido.status` (antes da venda, `pedido_temporario.status`) |
| Transições | `pedidos.pedido_historico`; as anteriores à venda ficam no `audit_log` e são copiadas na venda |
| Produto, peso, oferta, negociação e origem | leitura de `public.produto`, `produtos.produto_detalhe`, `public.fornecimento` (achado pelo vínculo `fornecimentos.fornecimento_oferta`, porque a Negociação grava a linha com id próprio) e do endereço do fornecedor em `public.endereco` |
| Destino, frete, pendências e o retrato do pedido para a API | `pedidos.audit_log` (só `INSERT`), em ações `ESTADO_*`; o registro mais recente vale |
| Outbox, eventos processados e idempotência HTTP | `pedidos.outbox`, `pedidos.processed_events`, `pedidos.idempotency_keys` |

Cancelamento antes da venda apaga a linha de `pedido_temporario`; a consulta continua mostrando o pedido `CANCELADO`, a partir do `audit_log`. Empresa, produto, negociação e oferta precisam existir no `public` com os UUIDs dos eventos: sem a oferta, a solicitação fica pendente e é reavaliada; sem a empresa compradora, a venda falha e vai para a DLT depois de 3 tentativas.

O peso unitário vem de `produtos.produto_detalhe` (migration 012); sem linha lá, do último `produto_cadastrado`/`produto_atualizado`; sem nenhum dos dois, produtos em `UN`, `CX` e `L` ficam em `PESO_AUSENTE`.

**Destino.** `public.pedido` só tem `endereco_destino_id` e o comprador informa cidade e UF. O serviço reaproveita o endereço do comprador com a mesma cidade e UF ou grava um em `public.endereco`, do tipo `ENTREGA`. Lá a cidade tem até 100 caracteres; a completa fica no `audit_log`.

Os testes de integração (`tests/test_postgres_integracao.py`) montam um banco descartável com os arquivos de `migracoes/bdsd` para cada teste.

## Cliente para UX e contratos verificados

O [adaptador HTTP e patch para a base de UX](integracoes/ux/README.md) permitem conectar as telas de Pedidos à API via gateway e token contextualizado. O pipeline executa os testes Node do adaptador e os testes Python com PostgreSQL/Redpanda, incluindo sincronização dos exemplos publicados com os contratos de produtores e consumidores.
