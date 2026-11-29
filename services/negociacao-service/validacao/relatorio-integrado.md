# Teste integrado local: Mercado, Negociação e Pedidos no kit — 28/11 e 29/11/2026

**Resultado: aprovado.** Na primeira rodada (28/11/2026), a negociação direta, a compra imediata e o leilão fecharam de ponta a ponta com os três serviços reais, no Compose do kit. Na segunda rodada (29/11/2026), os caminhos negativos entre serviços — reserva recusada na direta, leilão com uma oferta recusada e recálculo do lote antes dos lances, e leilão sem lance (`DESERTO`) — também fecharam de ponta a ponta, sem nenhuma mensagem nas DLTs. O defeito de prontidão do Mercado achado na primeira rodada foi confirmado como corrigido na segunda; nenhum defeito foi achado na Negociação nem no Pedidos.

Base:
- 1ª rodada (28/11/2026, caminhos de sucesso): repositório do grupo em `499a96a` e kit de Infraestrutura em `4720748`.
- 2ª rodada (29/11/2026, caminhos negativos): repositório do grupo em `f1a2205` (inclui `a4f142b` do Mercado, que corrige a prontidão na migração `0002`, e `ef2de16` do Pedidos, com recuperação e a migração `0002_validar_estrutura`) e kit de Infraestrutura em `95bef74`.

## 1. Ambiente

- Compose do kit (`docker-compose.yml`) com os overrides `compose.mercado.yml`, `compose.negociacao.yml` e `compose.pedidos.yml` deste repositório: duas réplicas de cada serviço e a migração de cada um.
- PostgreSQL primário do kit, cluster Redpanda de 3 brokers e os 27 tópicos do `init_topics.sh`, mais os 7 que ainda não estão no kit: `pedido_temporario_solicitado`, `reserva_estoque_recusada`, `produto_atualizado`, `entrega_concluida`, `frete_indisponivel`, `fornecimento_atualizado` e `demanda_cancelada`.
- [`kit-integrado.yml`](kit-integrado.yml): emissor de tokens de teste (o mesmo da demo), portas no host e o contorno do achado 2.
- [`roteiro_integrado.py`](roteiro_integrado.py): faz o papel do Produtos, do Fornecimento e da Demanda (publica os eventos no formato dos contratos) e das empresas (chama as APIs com o token de cada uma).

## 2. Evidências

| Verificação | Resultado | Limite da evidência |
|---|---|---|
| Migrações das três roles no banco do kit | Aprovadas: em 29/11 os três schemas terminaram na `0002` (em 28/11, Pedidos ainda na `0001`; a `0002_validar_estrutura` chegou em `ef2de16`) | Banco vazio, primeira subida. A saída de 29/11 guarda o código de saída e a versão final, não o log do Alembic |
| Prontidão das seis réplicas | Em 29/11: 200 nas duas réplicas de Mercado, Negociação e Pedidos (em 28/11 o Mercado respondia 503; achado 1 corrigido em `a4f142b`) | — |
| Direta com propostas | Mercado abre → Negociação recebe → Pedidos cria o pedido temporário → reserva confirmada → contraproposta de 7.00 e aceite → `VENDA_CONCLUIDA` de 70.00 para o Comprador A; demanda A de 50 para 40 no Mercado | Reserva confirmada pelo roteiro, no lugar do Fornecimento |
| Aceite antes da reserva | `409 RESERVA_PENDENTE` | — |
| Compra imediata | Fecha sozinha quando a reserva confirma: `ENCERRADO` a 8.00 e `VENDA_CONCLUIDA` de 40.00 | — |
| Leilão | Aceites dos dois fornecedores no Mercado → `leilao_iniciado` → `AGUARDANDO_RESERVAS` com 2 pedidos temporários → reservas → `ABERTO` → 2 lances → `ENCERRADO` com o Comprador B (671.65) | `dataFim` adiantado no banco da Negociação (abaixo) |
| Rateio do lance vencedor (RN-11) | Pedidos com 444.40 (oferta X, `valorItem` 440.00) e 227.25 (oferta Y, 225.00): soma 671.65, igual ao lance | — |
| Fechamento no Mercado | Leilão e direta `CONCLUIDA`; saldo das demandas abatido | — |
| Reserva recusada na direta | Mercado abre (`emNegociacao` 10.00, `saldoNegociavel` 40.00) → Negociação abre → Pedidos cria o pedido temporário → `reserva_estoque_recusada` → Pedidos cancela (`CANCELADO`, `RECUSADA`, `ESTOQUE_INSUFICIENTE`) e publica `pedido_atualizado` `RECUSADA` → Negociação vai a `RECUSADO` e publica `negociacao_fechada` `RECUSADO` → Mercado fecha como `SEM_ACORDO` e devolve o saldo da demanda A (`saldo` 50.00, `emNegociacao` 0.00, `saldoNegociavel` 50.00) | `reserva_estoque_recusada` publicada pelo roteiro, no lugar do Fornecimento |
| Leilão com uma oferta recusada (RN-05) | Lote inicial de 100.00 (X 60.00 e Y 40.00, `precoInicial` 780.00, `incrementoMinimo` 7.80, participações 0.6154 e 0.3846) → reserva de X confirmada e de Y recusada (`CANCELADO` no Pedidos) → antes dos lances, o leilão vai a `ABERTO` com o lote recalculado para `quantidadeTotal` 60.00, `precoInicial` 480.00, `incrementoMinimo` 4.80, oferta X `CONFIRMADA` com participação 1.0000 e oferta Y `RECUSADA` | Reservas confirmada e recusada pelo roteiro, no lugar do Fornecimento |
| Leilão sem lance (`DESERTO`) | Duas reservas confirmadas → `ABERTO` sem lances até `dataFim` → o agendador encerra como `DESERTO` (`compradorId` e `melhorLance` nulos, `totalLances` 0) → o Pedidos cancela os **dois** pedidos temporários (`CANCELADO`, `ENCERRADA`, `NEGOCIACAO_SEM_VENDA`) → o Mercado fecha como `SEM_ACORDO` e mantém as demandas A (50.00) e B (80.00) `AGUARDANDO` | `dataFim` adiantado no banco da Negociação (abaixo). Reservas confirmadas pelo roteiro, no lugar do Fornecimento |
| DLTs | `mercado.dlt`, `negociacao.dlt` e `pedidos.dlt` vazias no fim de cada dia (28/11 e 29/11) | Conferidas pela marca d'água no fim, fora do roteiro |
| Contratos de entrada compartilhados | O Produtos e o Fornecimento reais publicam os campos que o Mercado e o Pedidos exigem (`tipoTransporte` e `cadastradoEm`; `preco`, `quantidadeDisponivel`, `origem` e `criadoEm`), conferido no código do repositório deles | Leitura de código, não execução |

Saída completa das duas rodadas aprovadas: [`saida-integrado.txt`](saida-integrado.txt).

**Prazo do leilão.** O Mercado só aceita leilão de 1 h ou mais (`duracaoLeilaoHoras` ≥ 1). Para não esperar, o `data_fim` do leilão foi adiantado no banco da Negociação; o agendador encerrou o leilão no ciclo seguinte e publicou o `negociacao_fechada`, que o Pedidos e o Mercado consumiram. O encerramento no horário natural está coberto pela demo da Negociação e pelo CA-57.

## 3. Achados

| # | Onde | Achado | Situação |
|---|---|---|---|
| 1 | Mercado | O `/health/ready` respondia 503 em 28/11 (desde o commit `5385dcf`): `VERSAO_MIGRACAO` continuava `"0001"`, e o banco ficava na `0002_duracao_leilao` | Corrigido na issue [#29](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/29) (commit `a4f142b`), confirmado na rodada de 29/11 (200 nas duas réplicas) |
| 2 | Kit local | Na primeira subida, o `pg-primary` trava no `CREATE DATABASE` do init: `synchronous_standby_names` espera a réplica, que não conecta durante o init | Contornado no `kit-integrado.yml` (primário sem a exigência síncrona); não reportado |
| 3 | Kit local | A `pg-replica` nunca conecta: falta a entrada de replicação no `pg_hba.conf` do primário. Com a configuração síncrona, toda escrita ficaria travada | Réplica parada no teste; não reportado |
| 4 | Kit local | Se o `init_topics.sh` roda assim que o cluster responde saudável, tópicos podem faltar: em 29/11 o `pedido_criado` não foi criado, e as réplicas ficaram em 503. A causa provável é a criação antes de os três brokers entrarem | Contornado na execução: esperar os três brokers e conferir os 34 tópicos; não reportado |

Os achados 2 a 4 valem só para o Compose local; o banco da AWS é outro. Nenhum defeito novo nos serviços na rodada de 29/11.

**Cuidado ao simular o Fornecimento.** O Mercado consome o `estoque_atualizado` e troca o saldo da oferta pelo `quantidadeDisponivel` do evento. O evento de reserva precisa levar o saldo que sobrou, como o Fornecimento real faz; com zero, a oferta some da vitrine.

## 4. Fora do teste

- Gateway do kit: as chamadas foram direto às réplicas (Mercado e Pedidos na `app1`, Negociação na `app2`).
- Identity, Produtos, Fornecimento e Demanda reais: tokens do emissor de teste e eventos publicados pelo roteiro.

## 5. Como repetir

Na pasta do kit, com a imagem do emissor da demo construída (`docker compose -f compose.demo.yml build identity`) e um `.env` com as DSNs das roles (`MERCADO_DATABASE_URL`, `NEGOCIACAO_DATABASE_URL`, `DATABASE_URL` do Pedidos, as três de migração, `JWKS_URL=http://identity-teste:8000/.well-known/jwks.json` e os `*_PROJECT_DIR`):

```bash
docker compose --env-file .env -f docker-compose.yml -f <repo>/services/mercado-service/compose.mercado.yml -f <repo>/services/negociacao-service/compose.negociacao.yml -f <repo>/services/pedidos-service/compose.pedidos.yml -f <repo>/services/negociacao-service/validacao/kit-integrado.yml up -d pg-primary rp-0 rp-1 rp-2 identity-teste
```

Depois: criar os tópicos, rodar `mercado-migrate`, `negociacao-migrate` e `pedidos-migrate`, subir as seis réplicas e rodar o roteiro na rede `portal-net`. Fluxos de sucesso: `direta`, `leilao` e `fechar`. Caminhos negativos: `recusada`, `leilao-recusa`, `leilao-sem-lance` e, depois de adiantar o `data_fim` desse leilão, `deserto`:

```bash
docker run --rm --network portal-net -v <repo>/services/negociacao-service/validacao:/integ -e PYTHONPATH=/srv/negociacao -w /srv/negociacao negociacao-demo-popular python /integ/roteiro_integrado.py direta
```
