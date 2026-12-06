# Pedidos do Portal B2B

Implementação da [ESP-PED-001 v2.3](../../docs/pedidos/requisitos.md). Para cada oferta de uma negociação aberta, o serviço cria um pedido temporário, sem comprador, e acompanha a reserva no Fornecimento. No fechamento, conclui a venda dos pedidos alocados e cancela os demais. Depois, o comprador informa o destino, e os eventos da Logística levam o pedido até `ENTREGUE`.

A API de listagem inclui `produtoNome`, preservando o nome gravado no pedido. O [guia para UX](../../docs/pedidos/integracao/ux.md) descreve o contrato, o token real, os nomes das empresas e a apresentação separada do frete.

| Item | Onde |
|---|---|
| Portas (`EventBus`, `Clock`, `PedidosRepositorio`, `ChavesPublicas`) | `app/portas.py` |
| `create_app`, `reconciliar` e `criar_app_real` | `app/main.py` |
| Regras de cada tópico e da API-07 | `app/servico.py` e `app/dominio.py` |
| Validação de eventos e montagem das saídas | `app/contratos.py` |
| Rotas, JWT e erros RFC 7807 | `app/http.py` |
| Postgres, Kafka (outbox, consumidor e DLT) e JWKS | `app/adaptadores/` |
| Migração do schema `pedidos` | `migracoes/versions/0001_pedidos.py` |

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

- PostgreSQL 16;
- Redpanda, com os 14 tópicos;
- a migração;
- um emissor de JWT de teste;
- duas réplicas de Pedidos;
- o gateway Nginx em [localhost:18107](http://localhost:18107/docs);
- o Redpanda Console em [localhost:18091](http://localhost:18091), para ver as mensagens de cada tópico;
- o PostgreSQL em `localhost:15433` (banco `portal_b2b`, usuário `demo_admin`, senha `pedidos_demo_admin`), para abrir no DBeaver ou no pgAdmin.

Os dados e as credenciais valem só para a demonstração.

Para semear uma negociação com os eventos de teste dos parceiros (PROF-05), rode o comando abaixo. Ele leva P1 e P2 a `VENDA_CONCLUIDA` e P3 a `CANCELADO`, e imprime os IDs e um token de comprador.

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

Para parar o ambiente, use `docker compose -f compose.demo.yml stop`. Para apagar os dados, use `down -v`.

## Conectar ao kit da turma

O [override do Compose](compose.pedidos.yml) aponta `app1-pedidos` e `app2-pedidos` para este projeto. Use as variáveis de [.env.example](.env.example), o schema `pedidos`, a role de aplicação `svc_pedidos` e a role de migração fornecida pela Infra.

Antes da primeira inicialização, `migracoes/env.py` trava e inspeciona as tabelas legadas que `0001` substitui. Havendo registros ou falta de permissão para inspecionar, a migração interrompe sem apagar os dados. Tabelas de exemplo vazias podem ser substituídas. Migração offline (`--sql`) é recusada, pois não permite essa inspeção. A revisão `0002` verifica a estrutura v2.2 e permite atualizar um banco v2.2 já marcado como `0001`, preservando seus registros. Um schema legado incompatível interrompe a migração com diagnóstico e exige backup e conversão acordada com Infra.

## Deploy na AWS (ambiente de integração do kit)

O workflow [`.github/workflows/deploy-pedidos.yml`](../../.github/workflows/deploy-pedidos.yml), na raiz do repositório do grupo, é a versão de Pedidos do template atual da Infra. Ele mantém os testes do cliente UX e do fluxo PostgreSQL + Redpanda antes de acessar a AWS, faz a varredura Trivy e publica sequencialmente em `app1` e `app2`, abortando se a primeira réplica não ficar saudável. O workflow roda na `main` quando os contratos compartilhados, a documentação de Pedidos, o serviço ou o próprio workflow mudam; também pode ser iniciado em **Actions → Run workflow**.

O container lê as variáveis que o `docker-compose.aws.yml` do kit injeta, incluindo `DATABASE_URL`, `KAFKA_BOOTSTRAP_SERVERS`, `OTEL_SERVICE_NAME`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_PROTOCOL` e `ENVIRONMENT`. O serviço expõe métricas Prometheus padronizadas em `/metrics` e envia traces ao ADOT Collector por OTLP. Em ambiente local, a ausência de `OTEL_EXPORTER_OTLP_ENDPOINT` desativa só a exportação.

| Variável | Sem ela |
|---|---|
| `JWKS_URL` | Usa `http://usuarios-service:8101/.well-known/jwks.json` (rede interna da AWS) |
| `MIGRATION_DATABASE_URL` (role `portal_ddl`) | A Infra precisa executar `alembic upgrade head` até a revisão `0002` |
| `KAFKA_GROUP_ID` | `pedidos-service-v1` |
| `KAFKA_SECURITY_PROTOCOL` | `PLAINTEXT` no demo e no CI. Use `SASL_SSL` no Redpanda seguro da Infra. |
| `KAFKA_SASL_MECHANISM` | `SCRAM-SHA-256` quando SASL estiver habilitado. |
| `KAFKA_SASL_USERNAME` e `KAFKA_SASL_PASSWORD` | Credenciais fornecidas pela Infra, obrigatórias com SASL. |
| `KAFKA_SSL_CAFILE` | CA do broker. Na AWS, o kit monta `/etc/portal-certs/ca.crt`. |

Quando `MIGRATION_DATABASE_URL` existe, o container roda `alembic upgrade head` antes de subir. Uma trava no banco serializa as duas réplicas.

O `/health/ready` exige o schema na revisão `0002` e os 14 tópicos do Pedidos criados no broker. O workflow executa a suíte em PostgreSQL e Redpanda antes de publicar a imagem.

## Integração com o modelo do BDSD

`PEDIDOS_BDSD_HIBRIDO=1` ativa o adaptador do [DR-BD-002](https://github.com/zzMaverick/BDSD). O pedido temporário e o histórico ficam em `pedidos`. A partir da venda, o adaptador usa o mesmo `pedidoId` em `public.pedido.id` e acompanha os estados até `ENTREGUE`. O endereço oficial e a comissão pertencem às integrações que gerenciam esses dados. O adaptador preserva esses campos e os dados de uma venda já existente com outro conteúdo.

Use o modo híbrido com o baseline do Banco, `pedidos` na revisão `0002` e `svc_pedidos` com `USAGE` em `public`, `SELECT` e `INSERT` em `public.pedido` e `UPDATE` na coluna `status`. A prontidão verifica acesso às colunas e esses privilégios. Empresa, produto e negociação precisam existir no modelo oficial com os UUIDs dos eventos. O produtor de Negociação e o Banco precisam definir como seus IDs passam do schema `negociacao` para `public.processo_negociacao`.

O serviço tenta sincronizar na mesma transação da atualização do pedido. Se faltar uma referência no `public` ou uma aquisição de lock da operação passar de 250 ms, preserva a atualização e a outbox em `pedidos`, registra o motivo nos logs e tenta novamente durante a reconciliação. Quantidades fracionárias ou acima do limite do `INT` ficam exatas no pedido técnico e geram `BDSD_QUANTIDADE_INCOMPATIVEL` até que a representação oficial seja definida.

Os testes de integração usam PostgreSQL real. Para executá-los com o DDL completo do Banco, disponibilize o `01_estrutura.sql` em um caminho legível pelo processo de teste e use `PEDIDOS_BDSD_BASELINE` com esse caminho. Cada teste provisiona um banco descartável.

## Cliente para UX e contratos verificados

O [adaptador HTTP e patch para a base de UX](integracoes/ux/README.md) permitem conectar as telas de Pedidos à API via gateway e token contextualizado. O pipeline executa os testes Node do adaptador e os testes Python com PostgreSQL/Redpanda, incluindo sincronização dos exemplos publicados com os contratos de produtores e consumidores.
