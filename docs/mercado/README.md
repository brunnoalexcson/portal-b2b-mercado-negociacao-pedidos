# Mercado / Matching Engine (`mercado-service`)

Responsável: Brunno Alexcson. Porta `8105`, rotas `/api/v1/mercado`, schema PostgreSQL `mercado`, role `svc_mercado`.

O serviço acompanha, por produto, a oferta disponível e a demanda aberta do portal e decide como cada compra é negociada: negociação direta entre um comprador e a oferta que ele escolher, ou leilão em lote quando a demanda supera a oferta e os fornecedores aceitam a sugestão de leilão. É o bloco 5 do diagrama da arquitetura ("calcula oferta vs demanda, define modo de negociação, inicia leilões quando necessário").

## Situação em 02/12/2026 (v0.16)

| Item | Situação |
|---|---|
| Especificação (ESP-MRC-001 v0.16) | Em revisão no modelo ERS-LLM v1.2 do QA, pronta para o gate G1 (17 RFs, 59 CAs, decisões DG-01 a DG-70); submissão por issue no repositório do QA |
| Contratos de eventos | Schemas JSON e exemplos validados para os 12 tópicos; conferidos contra os contratos do Pedidos e do Fornecimento |
| Código (`services/mercado-service/`) | Implementado na estrutura do `pedidos-service`: 211 testes automatizados (Python 3.12, no build Docker) e fluxo real validado na demonstração local com duas réplicas, Redpanda e PostgreSQL. [Teste integrado no kit local](../../services/negociacao-service/validacao/relatorio-integrado.md) com Negociação e Pedidos aprovado em 28/11 e 29/11 (caminhos de sucesso e negativos, DLTs vazias). Deploy na AWS do kit pelo workflow `deploy-mercado.yml`, no modelo do Pedidos e da Negociação; o serviço está no servidor, e o funcionamento completo lá depende da Infra (INT-MRC-03) e do grupo de Banco de Dados (INT-MRC-06). Falta a evidência de concorrência com duas réplicas reais para os RNFs no gate G2 |
| Alinhamento com Pedidos | Fechado em 19/11 (INT-MRC-02): a ESP-PED-001 não muda |
| Alinhamento com Fornecimento e Produtos | Fechado em 25/11 (INT-MRC-05): o contrato de eventos v2.5 (23/11) registra o Mercado como consumidor dos 5 eventos de produto e oferta; o documento de requisitos (v0.13) e a ESP-PRD-001 (v2.3) foram alinhados no PR #45 e a issue #44 de `davicalvarenga/Sistema-MicServ-SD` foi fechada |
| Alinhamento com Compra e Demanda | Fechado em 26/11 (INT-MRC-04): as issues [#1](https://github.com/LuccaStuart/portal-b2b-compra-demanda/issues/1) e [#2](https://github.com/LuccaStuart/portal-b2b-compra-demanda/issues/2) foram respondidas, com todos os pedidos aceitos. A demanda não é editável na v1 e não haverá evento de expiração |
| Alinhamento com Negociação | Fluxo fechado em 19/11 (INT-MRC-01, ESP-NEG-001 v1.2) e mantido até a ESP-NEG-001 v1.7. Compra imediata (INT-MRC-10) e [issue #11](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/11) (rateio, incremento, D40 e participação no recálculo, INT-MRC-11) fechadas em 25/11 pela ESP-NEG-001 v1.3 e v1.4 |
| Alinhamento com Autenticação | Fechado em 25/11 (INT-MRC-07): a resposta do Identity na issue #4 (23/11) já está no §7.1 da ESP; o formato de erro do Mercado continua o do §10 |
| Status Report | Decisões marcadas com "Status Report: sim" na seção 13 da ESP |

## Documentos

- [Especificação ESP-MRC-001](requisitos.md): regras, rotas, eventos, erros, critérios de aceitação e decisões DG-01 a DG-70, pendências de integração INT-MRC-01 a INT-MRC-11 e pontos fora desta versão (seção 13).
- [Contratos de eventos](contratos/): um `<topico>.schema.json` (JSON Schema 2020-12) e um `<topico>.exemplo.json` por tópico consumido e publicado.

## Como o serviço funciona

**Balanço e vitrine**

1. Recebe produtos, ofertas e demandas pelos eventos dos serviços de origem.
2. A cada evento, recalcula o balanço do produto: oferta total (disponível livre das ofertas) × demanda total (saldo negociável das demandas abertas).
3. Mostra a vitrine do produto pelo menor preço (o "leilão reverso" do professor), pública para compradores e fornecedores, e indica quais ofertas servem para a demanda do comprador.
4. O balanço mostra só totais: nenhum fornecedor vê quem são os compradores.
5. Demanda com prazo vencido deixa de contar no balanço e não abre negociação direta; declarar a demanda expirada é do Demanda.

**Negociação direta (`VENDA_DIRETA`)**

1. O comprador escolhe uma oferta na vitrine e pede a negociação com a quantidade que quer (`POST /api/v1/mercado/negociacoes`).
2. O Mercado confere aptidão, preço máximo, saldo da demanda e disponível da oferta, e publica `modo_negociacao_definido`.
3. A Negociação abre a direta com o mesmo `negociacaoId` e pede o pedido temporário ao Pedidos (`pedido_temporario_solicitado`).
4. Uma demanda pode ter várias negociações abertas com ofertas diferentes, até o seu saldo (atendimento parcial).
5. Compra imediata: com `"compraImediata": true`, o comprador compra pelo preço da oferta, sem troca de propostas. A Negociação encerra a direta sozinha quando a reserva é confirmada.

**Leilão (`LEILAO_DIRETO`)**

1. Quando há oferta e a demanda passa da oferta acima do percentual configurado (`EXCESSO_DEMANDA_MINIMO_PERCENTUAL`, padrão 0), abre uma sugestão de leilão para os fornecedores do produto.
2. Cada fornecedor decide se entra no lote e com quanto; pode alterar ou sair até T1.
3. O lote fecha (T1) no fim da janela de adesão, quando todos os fornecedores elegíveis entraram ou quando o gatilho do passo 1 deixa de valer (a oferta volta a cobrir a demanda ou chega a zero).
4. Em T1, o Mercado calcula o preço inicial (soma de quantidade × preço), o incremento mínimo e a participação de cada fornecedor no valor do lote, e publica `modo_negociacao_definido` e `leilao_iniciado`. T2 = T1 + duração do leilão: 24 h por padrão, ou a escolhida pelo fornecedor que abriu a janela de adesão.
5. A Negociação pede o pedido temporário de cada item e só libera os lances com todas as reservas confirmadas. Item com reserva recusada sai do lote antes do primeiro lance, e ela recalcula o preço inicial.
6. Lances, vencedor e rateio do valor são da Negociação. O Mercado recebe o `negociacao_fechada` para atualizar o saldo das demandas; só o primeiro fechamento de cada negociação é aplicado.

Fora do escopo: conduzir propostas e lances, criar pedidos, reservar estoque, compra conjunta, preço uniforme, notificações por e-mail ou push.

## Fronteira com os outros serviços

| Direção | Tópico | Com quem | Chave |
|---|---|---|---|
| Publica | `modo_negociacao_definido` | Negociação | `negociacaoId` |
| Publica | `leilao_iniciado` | Negociação, front-end | `negociacaoId` |
| Publica | `mercado.dlt` | operação, QA | chave original |
| Consome | `produto_cadastrado`, `produto_atualizado` | Produtos | `produtoId` |
| Consome | `fornecimento_criado`, `fornecimento_atualizado`, `estoque_atualizado` | Fornecimento | `fornecimentoId` |
| Consome | `demanda_criada`, `demanda_recorrente_gerada`, `demanda_cancelada` | Compra e Demanda | `demandaId` |
| Consome | `negociacao_fechada` | Negociação | `negociacaoId` |

## Fluxo combinado com Negociação e Pedidos (19/11)

Segue o diagrama: o Mercado inicia os leilões e publica `modo_negociacao_definido` e `leilao_iniciado`; a Negociação fica com lances, regras e vencedor.

| Etapa | Quem faz |
|---|---|
| Balanço, sugestão, vitrine e formação do lote (aceites e T1) | Mercado |
| Abrir a direta ou o leilão com o `negociacaoId` do Mercado | Negociação |
| Pedido temporário de cada oferta (`pedido_temporario_solicitado`) | Negociação pede; Pedidos cria e reserva |
| Lances só com todas as reservas confirmadas; item recusado sai antes do primeiro lance | Negociação |
| Vencedor, rateio e `negociacao_fechada` | Negociação |
| Destino da entrega | O comprador informa no Pedidos depois da venda |

**Combinado com a Negociação** (INT-MRC-01, aceito na ESP-NEG-001 v1.2 em 19/11)
- Abrir a direta e o leilão consumindo `modo_negociacao_definido` e `leilao_iniciado`, em vez de criá-los por HTTP.
- Esperar as reservas antes dos lances e recalcular o lote se um item sair.
- Datas do leilão pelo sistema, rateio pela participação no valor e incremento mínimo enviados pelo Mercado.
- `demandaId` opcional no lance e no `negociacao_fechada`.

**Pedidos**: nada muda na ESP-PED-001; a referência à ESP-MRC-001 v0.5 foi atualizada em 19/11 (commit `8091833`).

## Pendências com outros grupos

| Grupo | Pendência |
|---|---|
| Infra | [Issue #9](https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra/issues/9), aberta em 01/12, que substitui a [#6](https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra/issues/6) (INT-MRC-03). No kit em 01/12 (`e36991a`): falta criar `demanda_cancelada` (produtor `demanda-service`, combinado na [issue #2 do Compra e Demanda](https://github.com/LuccaStuart/portal-b2b-compra-demanda/issues/2)) e, no CONTRACTS.md, tirar o Mercado de `lance_realizado` (fica sem consumidor na v1, DG-41) e incluí-lo em `negociacao_fechada` |
| Banco de Dados | [Issue #4](https://github.com/zzMaverick/BDSD/issues/4) em `zzMaverick/BDSD`, aberta em 01/12 (INT-MRC-06): versionar em `migrations/` o DDL idempotente do schema `mercado` (migrações `0001` a `0003`, testado no PostgreSQL 17.6) e registrar que o Mercado não usa as tabelas do `public` do DR-BD-002 |
| UX/UI | Telas de vitrine, sugestão de leilão e contexto do leilão |
| QA | Revisar a ESP-MRC-001 v0.15 no gate G1; submissão por issue no [repositório do QA](https://github.com/AmandaBfa/AED---Processo-e-Artefato-SD-) (INT-MRC-09) |
