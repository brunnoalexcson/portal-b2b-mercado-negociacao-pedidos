# Pedidos (`pedidos-service`)

Responsável: Daniel Junio. Porta `8107`, rotas `/api/v1/pedidos`, schema PostgreSQL `pedidos`, role `svc_pedidos`.

Situação atualizada em 13/12/2026, com a ESP-PED-001 v2.4. O [guia de integração com UX](integracao/ux.md) descreve como as telas consomem a API.

O serviço registra o pedido que bloqueia o estoque de uma oferta durante a negociação e acompanha esse pedido até a entrega. Quando um leilão ou uma negociação direta abre, nasce um **pedido temporário, sem comprador**, para cada oferta. Esse pedido reserva o estoque no Fornecimento. No fechamento, Pedidos efetiva os pedidos vendidos (`VENDA_CONCLUIDA`, com comprador e valor rateado) e cancela os demais. Depois da venda, o comprador informa o destino, a Logística cota e seleciona o frete, e a entrega encerra o pedido.

## Situação em 13/12/2026

| Item | Situação |
|---|---|
| Especificação (ESP-PED-001 v2.4) | No modelo **ERS-LLM v1.2 do QA**, como a ESP-MRC-001. A v2.3 incluiu `produtoNome` na listagem; a v2.4 passou a gravar no modelo do grupo de Banco, com os IDs principais em UUID e quantidade inteira. |
| Contratos de eventos | Schemas JSON 2020-12 e exemplos para os 14 tópicos consumidos e publicados. |
| Código (`services/pedidos-service/`) | 11 tópicos consumidos, API-01 a API-07, outbox e DLT. Grava no modelo do BDSD, sem migração própria na AWS. |
| Testes | 129 testes e 46 testes Node do cliente de UX, aprovados no deploy. O QA aprovou o Pedidos (39 de 39 critérios). |
| AWS | Em 13/12, 153 de 153 verificações da API por perfil e um fluxo completo pelo portal (demanda → venda direta → `VENDA_CONCLUIDA` → destino → frete aberto na Logística). Relatório em [`testes-manuais-aws-2026-12-13`](../../services/pedidos-service/validacao/testes-manuais-aws-2026-12-13/relatorio.md). |

## Documentos

- [Especificação ESP-PED-001](requisitos.md): modelo ERS-LLM v1.2, com portas, regras, API, eventos, critérios de aceitação, RNFs, e decisões (§13).
- [Contratos de eventos](contratos/): um `<topico>.schema.json` e um ou mais `<topico>[.variante].exemplo.json` por tópico.

## Como o serviço funciona

1. **Pedido temporário.** Para cada oferta que entra numa negociação, Pedidos cria um pedido `CRIADO` com `compradorId: null` e publica `pedido_criado`. Fornecimento reserva o estoque.
2. **Reserva.** A confirmação (`estoque_atualizado` `RESERVA`) muda `reservaSituacao` para `CONFIRMADA`. A recusa (`reserva_estoque_recusada`) cancela o pedido. Nos dois casos, Pedidos publica `pedido_atualizado`, que a Negociação usa para aceitar ou não a oferta no lote.
3. **Fechamento.** No `negociacao_fechada` `ENCERRADO`, os pedidos de `alocacoes` vão a `VENDA_CONCLUIDA` e o Fornecimento dá baixa. Os demais vão a `CANCELADO` e o Fornecimento libera. Em `DESERTO`, `RECUSADO` e `EXPIRADO`, todos são cancelados.
4. **Destino.** O comprador informa o destino (`PUT /api/v1/pedidos/{id}/destino`). O pedido vai a `AGUARDANDO_FRETE`, e a Logística começa a cotar.
5. **Frete e entrega.** `frete_selecionado` leva a `FRETE_SELECIONADO`, inclusive na troca de transportadora. `entrega_concluida` leva a `ENTREGUE`. `frete_indisponivel` não cancela, porque a baixa já ocorreu.

Fora do escopo: nota fiscal, pagamento, comissão, cancelamento manual e estorno (fora do Portal na v1); matching (Mercado); lances e rateio (Negociação); saldo de estoque (Fornecimento); escolha da transportadora e rastreio (Logística).

## Fronteira com os outros serviços

| Direção | Tópico | Com quem | Chave |
|---|---|---|---|
| Consome | `pedido_temporario_solicitado` (tópico novo) | Negociação | `negociacaoId` |
| Consome | `negociacao_fechada` | Negociação | `negociacaoId` |
| Consome | `produto_cadastrado`, `produto_atualizado` | Produtos | `produtoId` |
| Consome | `fornecimento_criado`, `estoque_atualizado` | Fornecimento | `fornecimentoId` |
| Consome | `reserva_estoque_recusada` (tópico novo) | Fornecimento | `pedidoId` |
| Consome | `solicitacao_frete_criada` | Logística | `solicitacaoFreteId` |
| Consome | `frete_selecionado`, `entrega_concluida`, `frete_indisponivel` | Logística | `pedidoId` |
| Publica | `pedido_criado` | Fornecimento, Logística | `pedidoId` |
| Publica | `pedido_atualizado` | Fornecimento, Logística, Negociação | `pedidoId` |
| Publica | `pedidos.dlt` | operação, QA | chave original |

A API usa o JWT RS256 do Identity-Service, validado localmente pela JWKS. Erros em `application/problem+json` com `codigo` e `correlationId`.

## Fluxo combinado no grupo: quem pede o pedido temporário

Combinado em 19/11 entre Mercado, Negociação e Pedidos (ESP-MRC-001 v0.5, DG-37 a DG-39 e DG-51):

```text
Mercado forma o lote ──leilao_iniciado / modo_negociacao_definido──► Negociação
Negociação ──pedido_temporario_solicitado (um por item)──► Pedidos ──pedido_criado──► Fornecimento reserva
Pedidos ──pedido_atualizado (reservaSituacao)──► Negociação
   item com reserva recusada sai do lote antes do primeiro lance
   os lances só começam com a reserva de todos os itens confirmada
Negociação ──negociacao_fechada (alocacoes, compradorId)──► Pedidos
```

Pedidos não consome eventos do Mercado. O pedido temporário nasce sem comprador, na direta e no leilão, e o destino vem depois, pela API de Pedidos. O `demandaId` que o Mercado acrescenta ao `negociacao_fechada` é aceito e ignorado.

## Pendências

| Grupo | Pendência |
|---|---|
| UX | Tela de Pedidos ligada à API e funcionando; nas telas do Mercado e da Negociação, preço e data aparecem como "NaN" e a demanda nova como "Encerrada". O proxy do portal devolve 404/400 onde a API daria 422 |
| Logística | Conferir na AWS o caminho de `AGUARDANDO_FRETE` até `ENTREGUE` (cotação, escolha do frete e entrega) |
| Banco de Dados, Infra e Logística | Limpar os dados de teste da AWS; os pedidos de teste do QA já têm frete aberto (issue #63) |
| Professor | Nota fiscal e cancelamento manual fora da v1; prazo para o comprador informar o destino |
