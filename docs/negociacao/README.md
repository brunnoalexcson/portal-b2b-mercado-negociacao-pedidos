# Negociação e Leilão (`negociacao-service`)

Responsável: Caio Almeida Oliveira. Porta `8106`, rotas `/api/v1/negociacoes`, role `svc_negociacao`. Grava nas tabelas do grupo de Banco: `processo_negociacao`, `negociacao_detalhe`, `negociacao_lance`, `negociacao_proposta` e `fornecimento` no `public`, o vínculo `fornecimentos.fornecimento_oferta` e as tabelas técnicas do schema `negociacao`.

O serviço conduz as negociações que o Mercado define: leilões em que compradores disputam o lote de uma ou mais ofertas do mesmo produto, e negociações diretas de preço entre um comprador e um fornecedor. No fim, ele informa o resultado ao Pedidos, que efetiva ou cancela os pedidos temporários criados na abertura, e ao Mercado, que atualiza o saldo das demandas.

## Situação em 10/12/2026

| Item | Situação |
|---|---|
| Especificação (ESP-NEG-001 v1.15) | No modelo **ERS-LLM v1.2 do QA** (16 RFs, 63 critérios de aceitação em Gherkin, 24 regras, 12 RNFs). Revisão da v1.7 no gate G1 em [QA#4](https://github.com/AmandaBfa/AED---Processo-e-Artefato-SD-/issues/4); revisão da v1.13 pedida em 10/12; a v1.14 só atualiza situações, e a v1.15 registra o CA-58 como não atendido (D61), sem mudar comportamento |
| Contratos de eventos | Schemas JSON e exemplos para os 7 tópicos, validados também contra os schemas do Mercado e do Pedidos |
| Código (`services/negociacao-service/`) | Negociação direta com propostas, compra imediata e expiração; leilão com reservas, recálculo do lote, lances com sigilo e encerramento com rateio; idempotência HTTP e consumo idempotente com DLT. 218 testes automatizados e 16 de fluxo real na demonstração com duas réplicas, Redpanda e PostgreSQL. Swagger em `/docs` com resumo, exemplo e erros por código em cada rota, e botão Authorize; na demonstração, o emissor de tokens de teste fica em `localhost:18107`, a tela web de teste em `localhost:18108` ([telas](telas/README.md)) e o roteiro automatizado em `./demo/apresentar.sh` |
| AWS | Publicado desde 29/11 e pronto (`/health/ready` 200) desde 07/12, sobre o RDS do grupo de Banco; a última versão (vínculo da oferta) subiu em 10/12 (merge `16f9e9f`). Falta testar o fluxo completo com Mercado e Pedidos ([#41](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/41)) |
| Validação | [Validação operacional](../../services/negociacao-service/validacao/relatorio-operacional.md) e [teste integrado no kit local](../../services/negociacao-service/validacao/relatorio-integrado.md) com Mercado e Pedidos aprovados em 29/11, no modelo antigo (schema próprio). Relatório final do QA (07/12): 56 de 63 critérios, com CA-57 e CA-58 em aberto ([#46](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/46)) e o CA-60 reescrito ([#57](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/57)) |
| Alinhamento com Mercado e Pedidos | Fechado em 19/11 (INT-NEG-01 a INT-NEG-03); INT-NEG-13 fechada com o Pedidos; IDs com até 64 caracteres no Mercado desde a v0.6 (INT-NEG-12, fechada em 22/11) |

## Documentos

- [Especificação ESP-NEG-001](requisitos.md): regras, rotas, eventos, erros, critérios de aceitação e decisões (seção 13).
- [Contratos de eventos](contratos/): um `<topico>.schema.json` (JSON Schema 2020-12) e um `<topico>.exemplo.json` por tópico.

## Como o serviço funciona

**Leilão (`LEILAO_DIRETO`)**

1. O Mercado forma o lote pela sugestão de leilão e publica `leilao_iniciado`, com as ofertas, o preço inicial, o incremento mínimo, a participação de cada oferta no valor do lote, `dataInicio` e `dataFim`.
2. O serviço abre o leilão em `AGUARDANDO_RESERVAS` e pede um **pedido temporário** sem comprador para cada oferta, que reserva o estoque.
3. Quando nenhuma reserva está pendente, os lances são liberados (`ABERTO`). A oferta recusada sai do lote, e o preço inicial, o incremento e as participações são recalculados. Sem nenhuma reserva confirmada, o leilão termina `DESERTO` na hora.
4. Até `dataFim`, compradores dão lances. O lance é o **valor total** do lote: o primeiro precisa ser maior ou igual ao preço inicial, e cada lance seguinte, pelo menos o melhor lance mais o incremento mínimo. O comprador pode informar a sua demanda (`demandaId`).
5. Em `dataFim`, o leilão fecha sozinho:
   - com lance, fica `ENCERRADO`, e o valor é rateado na proporção exata do valor de cada oferta no lote (os centavos que sobram vão para a oferta de maior valor);
   - sem lance, ou com reserva ainda pendente, fica `DESERTO`.

**Negociação direta (`VENDA_DIRETA`)**

1. O comprador pede a negociação no Mercado, que publica `modo_negociacao_definido`. O serviço abre a negociação com a proposta do fornecedor pelo preço da oferta e pede o pedido temporário.
2. A vez começa com o comprador. As partes alternam contrapropostas de preço unitário, nunca acima do preço da oferta. A parte da vez pode aceitar (`ENCERRADO`, com a reserva confirmada), e qualquer uma pode recusar (`RECUSADO`).
3. Depois de 48 h sem resposta, a negociação vira `EXPIRADO`.
4. **Compra imediata:** se o comprador pediu a compra pelo preço anunciado (`compraImediata` no pedido ao Mercado), ninguém propõe, aceita ou recusa. A negociação fecha sozinha: `ENCERRADO` quando a reserva confirma, `RECUSADO` se ela for recusada, `EXPIRADO` depois de 48 h sem reserva.

Fora do escopo:
- comparar oferta × demanda, sugerir o leilão, formar o lote e validar a negociação direta (Mercado);
- o "leilão reverso", que é a vitrine do Mercado;
- criar ou cancelar pedidos (Pedidos);
- reservar estoque (Fornecimento);
- cancelar leilão, encerrar manualmente ou ter um administrador;
- republicar automaticamente um fechamento recusado pelo Pedidos (a recusa fica na `pedidos.dlt`, combinado com o Pedidos);
- SSE ou WebSocket.

## Fronteira com os outros serviços

| Direção | Tópico | Com quem | Chave |
|---|---|---|---|
| Consome | `leilao_iniciado` | Mercado | `negociacaoId` |
| Consome | `modo_negociacao_definido` (só `VENDA_DIRETA`) | Mercado | `negociacaoId` |
| Consome | `pedido_atualizado` | Pedidos | `pedidoId` |
| Publica | `pedido_temporario_solicitado` (tópico novo) | Pedidos | `negociacaoId` |
| Publica | `lance_realizado` | front-end, auditoria | `negociacaoId` |
| Publica | `negociacao_fechada` | Pedidos, Mercado | `negociacaoId` |
| Publica | `negociacao.dlt` | operação, QA | chave original |

Não consome eventos do Fornecimento, da Demanda nem do Identity. A autenticação usa o JWT RS256 do Identity-Service, validado localmente pelo JWKS.

## Pendências com outros grupos

| Grupo | Pendência |
|---|---|
| Banco de Dados e Autenticação | Empresas em `public.empresa`: o Identity não vai gravá-las ([zzMaverick/BDSD#27](https://github.com/zzMaverick/BDSD/issues/27)) e o evento `empresa_atualizada` ainda está desligado na AWS ([#58](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/58)); a tabela ainda não tem dono. Sem a empresa, lance e proposta respondem 422 `REFERENCIA_INEXISTENTE` |
| QA | Revisar a versão atual da ESP-NEG-001 (v1.15) no gate G1 ([QA#4](https://github.com/AmandaBfa/AED---Processo-e-Artefato-SD-/issues/4)) e retestar o CA-60 ([#57](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/57)) |

## Pendências da Negociação

- Enxugar o schema `negociacao` (migração 014, provisória): `negociacao.negociacao` e `negociacao.oferta_leilao` repetem comprador, oferta, pedido e reserva, que já estão no `public`. Fica com a Negociação depois da apresentação, combinado na [zzMaverick/BDSD#13](https://github.com/zzMaverick/BDSD/issues/13); o grupo de Banco aplica a migração. Antes, conferir coluna por coluna: `oferta_id`, `pedido_id` e o `comprador_id` da direta não têm equivalente no `public` (resposta de 07/12 na mesma issue).
