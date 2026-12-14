# Mercado / Matching Engine (`mercado-service`)

Responsável: Brunno Alexcson. Porta `8105`, rotas `/api/v1/mercado`, schema PostgreSQL `mercado`, role `svc_mercado`.

O serviço acompanha, por produto, a oferta disponível e a demanda aberta do portal e decide como cada compra é negociada: negociação direta entre um comprador e a oferta que ele escolher, ou leilão em lote quando a demanda supera a oferta e os fornecedores aceitam a sugestão de leilão. É o bloco 5 do diagrama da arquitetura ("calcula oferta vs demanda, define modo de negociação, inicia leilões quando necessário").

## Situação em 12/12/2026 (v0.22)

| Item | Situação |
|---|---|
| Especificação (ESP-MRC-001 v0.23) | Modelo ERS-LLM v1.2 do QA (17 RFs, 60 CAs, decisões DG-01 a DG-73). [Parecer do QA](https://github.com/AmandaBfa/AED---Processo-e-Artefato-SD-/blob/main/docs/portal-b2b-mercado-negociacao-pedidos/por-microsservico/relatorio-mercado.md) em 03/12: aprovado com ressalvas, com os 59 critérios atendidos (100%), medidos na v0.14 (commit `e21df5f`) |
| Contratos de eventos | Schemas JSON e exemplos validados para os 12 tópicos, com IDs em UUID (`format: uuid`) e quantidades inteiras (DG-71); conferidos contra os contratos do Pedidos e do Fornecimento. Os exemplos publicados pelo Fornecimento (desde 06/12) e pelo Compra e Demanda (desde 10/12) também usam UUID |
| Código (`services/mercado-service/`) | Implementado na estrutura do `pedidos-service`: 271 testes automatizados (Python 3.12, no build Docker e na demonstração) e fluxo real validado na demonstração local com duas réplicas, Redpanda e PostgreSQL. [Teste integrado no kit local](../../services/negociacao-service/validacao/relatorio-integrado.md) com Negociação e Pedidos aprovado em 28/11 e 29/11 (caminhos de sucesso e negativos, DLTs vazias). Conexão Kafka com SASL_SSL (v0.17). A leitura de produtos e ofertas do `public` (`MERCADO_BDSD_HIBRIDO=1`, DG-72) fica desligada na AWS, onde o Mercado recebe produtos e ofertas só pelos eventos (v0.22). Duração do leilão em minutos (1 a 59) no aceite que já fecha o lote, para demonstrar o fim de um leilão (DG-73, v0.23). Falta a evidência de concorrência com duas réplicas reais para os RNFs no gate G2 |
| AWS | Deploy pelo workflow `deploy-mercado.yml`, no modelo do kit (varredura do Trivy e rolling update `app1` → `app2`, v0.20), com o schema `mercado` criado pela migração 011 do BDSD. Em 10/12, pela API: venda direta até o pedido em `VENDA_CONCLUIDA` e leilão completo (sugestão, aceite, `LEILAO_DIRETO`, lance e encerramento, com o pedido criado). Em 14/12, pelo portal: venda direta com compra imediata e leilão de 3 min (`duracaoLeilaoMinutos`) até o pedido. No relatório diário do QA de 10/12, o grupo passou nas 27 verificações feitas na AWS. Desde a noite de 10/12, a API só responde pelo domínio oficial `https://portal-b2b.printf-pedro.com.br` |
| Telas do portal | Ligadas à API real pelo UX em 11/12 (commit `0caf4f5` do `portal-b2b-UI-UX`): repasse `/api/mercado/*` → `/api/v1/mercado/*` com o token da sessão, nas rotas API-04 a API-13. Campos das telas e aceite em minutos corrigidos em 14/12 ([UI-UX#35](https://github.com/HugoParzival007/portal-b2b-UI-UX/issues/35), commit `e161846`). Cliente de referência em [`services/mercado-service/integracoes/ux/`](../../services/mercado-service/integracoes/ux/) |
| Alinhamento com Pedidos | Fechado em 19/11 (INT-MRC-02): a ESP-PED-001 não muda |
| Alinhamento com Fornecimento e Produtos | Fechado em 25/11 (INT-MRC-05): o contrato de eventos v2.5 (23/11) registra o Mercado como consumidor dos 5 eventos de produto e oferta; o documento de requisitos (v0.13) e a ESP-PRD-001 (v2.3) foram alinhados no PR #45 e a issue #44 de `davicalvarenga/Sistema-MicServ-SD` foi fechada. A v2.8 do contrato (04/12, quantidades inteiras e `quantidadeReservada` sempre 0) não muda o consumo do Mercado |
| Alinhamento com Compra e Demanda | Fechado em 26/11 (INT-MRC-04): as issues [#1](https://github.com/LuccaStuart/portal-b2b-compra-demanda/issues/1) e [#2](https://github.com/LuccaStuart/portal-b2b-compra-demanda/issues/2) foram respondidas, com todos os pedidos aceitos. A demanda não é editável na v1 e não haverá evento de expiração |
| Alinhamento com Negociação | Fluxo fechado em 19/11 (INT-MRC-01, ESP-NEG-001 v1.2) e mantido até a ESP-NEG-001 v1.7. Compra imediata (INT-MRC-10) e [issue #11](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/11) (rateio, incremento, D40 e participação no recálculo, INT-MRC-11) fechadas em 25/11 pela ESP-NEG-001 v1.3 e v1.4 |
| Alinhamento com Autenticação | Fechado em 25/11 (INT-MRC-07): a resposta do Identity na issue #4 (23/11) já está no §7.1 da ESP; o formato de erro do Mercado continua o do §10 |
| Alinhamento com Banco de Dados | Fechado em 09/12 (INT-MRC-06): o schema `mercado` vem da migração 011 do BDSD ([PR #19](https://github.com/zzMaverick/BDSD/pull/19)), equivalente às migrações `0001` a `0003` do serviço, e a [BDSD#12](https://github.com/zzMaverick/BDSD/issues/12) foi fechada. Na AWS, o Mercado não lê nem grava o `public` |
| Status Report | Decisões marcadas com "Status Report: sim" na seção 13 da ESP |

## Documentos

- [Especificação ESP-MRC-001](requisitos.md): regras, rotas, eventos, erros, critérios de aceitação e decisões DG-01 a DG-72, pendências de integração INT-MRC-01 a INT-MRC-11 e pontos fora desta versão (seção 13).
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
| Infra | Nenhuma. A [issue #9](https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra/issues/9) (INT-MRC-03) foi atendida no kit: o `CONTRACTS.md` tirou o Mercado de `lance_realizado` (DG-41) e o incluiu em `negociacao_fechada` em 02/12 (`cab3ad1`), e o `scripts/init_topics.sh` cria o `demanda_cancelada` desde 03/12 (`edc553c`). Para o cluster Redpanda seguro (SASL_SSL), o Mercado já lê as variáveis do kit (v0.17) |
| Banco de Dados | Nenhuma em aberto. A [BDSD#12](https://github.com/zzMaverick/BDSD/issues/12) foi fechada em 09/12, com o schema `mercado` pela migração 011, e a [BDSD#7](https://github.com/zzMaverick/BDSD/issues/7) em 07/12 (INT-MRC-06). O schema da 011 é provisório: a migration que o enxuga fica para quando o serviço usar o `public` |
| UX/UI | Só exibição: o "Preço inicial" do detalhe do leilão aparece "/ kg" (é o valor do lote) e a dica de quantidade do aceite fala em 2 casas decimais (a API aceita só inteiros). As telas estão na API real desde 11/12 (INT-MRC-08), e a [UI-UX#35](https://github.com/HugoParzival007/portal-b2b-UI-UX/issues/35) corrigiu em 14/12 os campos das telas do Mercado e o aceite em minutos |
| Produtos | Cadastrar pela API, com unidade do contrato, os produtos gravados direto no banco (F-27 do QA): sem o `produto_cadastrado`, o Mercado não os conhece |
| QA | As issues [#61](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/61) e [#62](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/issues/62), abertas e respondidas em 10/12, aguardam o reteste: na #61, o produto testado tem a unidade `pacote`, fora do contrato; na #62, as mensagens de 404 e 422 mudaram na v0.21. [Parecer de 03/12](https://github.com/AmandaBfa/AED---Processo-e-Artefato-SD-/blob/main/docs/portal-b2b-mercado-negociacao-pedidos/por-microsservico/relatorio-mercado.md): aprovado com ressalvas, 59 de 59 critérios na v0.14; o risco R-01 (deploy sem testes) foi corrigido em 02/12. A conformidade ainda não foi medida de novo para a v0.18, que muda as quantidades para inteiras e os IDs para UUID (DG-71) nas CA-27, CA-28, CA-32 e CA-36 (INT-MRC-09) |
