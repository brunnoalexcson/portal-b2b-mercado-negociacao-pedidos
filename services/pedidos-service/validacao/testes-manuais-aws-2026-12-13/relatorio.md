# Testes manuais do Pedidos na AWS — 10/12 e 13/12/2026

**Ambiente:** `https://portal-b2b.printf-pedro.com.br` (AWS Integração), com o Pedidos no commit `7dfc1ea`.
**Rodadas:** em 10/12 o servidor ainda não tinha pedidos. Em 13/12 havia pedidos reais, o portal já estava ligado à API e um fluxo completo foi feito pela tela.
**Login:** cada pessoa entrou com a própria conta. Nenhuma senha nem token foi gravado.

Arquivos desta pasta:

- `testar-pedidos-aws.ps1`: roteiro em PowerShell. Pede a senha de cada persona com entrada oculta e testa a API por perfil. Por padrão não grava nada; só grava com `-GravarDestino`.
- `cotar-frete.ps1`: envia, como transportadora, uma cotação para uma solicitação de frete. Também pede a senha com entrada oculta.
- `resultados-pedidos-aws-2026-12-10.json` e `resultados-pedidos-aws-2026-12-13.json`: as respostas de cada rodada, sem tokens.

## Resumo

- **API de Pedidos:** 153 de 153 verificações passaram em 13/12, com 4 personas em 7 contextos e 5 pedidos reais. Em 10/12 tinham passado 95 de 95, com o servidor ainda vazio.
- **Tela de Pedidos do portal:** usa a API real desde 12/12 (UI-UX#24 e kit-infra#19). Lista, filtro, paginação, detalhe, histórico e envio de destino funcionam.
- **Fluxo completo pelo portal:** demanda → venda direta → pedido em `VENDA_CONCLUIDA` em 1,5 s → destino → solicitação de frete na Logística → cotação da transportadora → frete escolhido pelo comprador → pedido em `FRETE_SELECIONADO`. Só a entrega (`ENTREGUE`) não foi conferida, porque a coleta está prevista para 14/12.
- **Nenhuma falha no Pedidos.** Os problemas encontrados ficam nas telas do Mercado e da Negociação (UX) e estão na seção 5.

## 1. API de Pedidos por perfil (13/12, chamada direta com token do Identity)

| Contexto | Pedidos | Resultado |
|---|---|---|
| comprador / Filial / BUYER | 4 (os que a Filial comprou) | Lista, 6 filtros, paginação, detalhe e histórico dos 4: 200 |
| comprador / Matriz / BUYER | 0 (a Matriz não comprou) | 200, lista vazia |
| vendedor / Matriz / SUPPLIER | 5 (os 4 da Filial + o temporário `b4670168`, sem comprador) | Detalhe e histórico dos 5: 200 |
| administrador / Matriz / SUPPLIER e TENANT_ADMIN | 5 | Detalhe e histórico dos 5: 200 |
| administrador / Matriz / BUYER | 0 | 200, lista vazia |
| transportador / CARRIER | — | Lista e detalhe: 403 `ACESSO_NEGADO` |

| Teste | Esperado | Obtido |
|---|---|---|
| Sem token / token adulterado | 401 `TOKEN_INVALIDO` | 401 |
| Token do login sem contexto (4 personas) | 403 | 403 |
| `status=XYZ`, `size=101`, `page=0`, ID `abc` | 422 `VALIDACAO_INVALIDA` | 422 |
| UUID inexistente | 404 `PEDIDO_NAO_ENCONTRADO` | 404 |
| Pedido de outra empresa (Filial × Matriz, nos dois sentidos) | 404 | 404 (7 casos) |
| Destino com cidade vazia, UF inválida, campo fora do contrato, corpo inválido ou data no passado | 422 | 422 |
| Destino em pedido de outra empresa | 404 | 404 |
| Destino enviado pelo vendedor, pelo admin-SUPPLIER ou pelo TENANT_ADMIN | 403 | 403 |
| Repetir o mesmo destino em pedido `AGUARDANDO_FRETE` | 200, sem versão nova | 200, 4 → 4 versões |
| Enviar outro destino depois | 409 `TRANSICAO_INVALIDA` | 409 |

O pedido temporário que ficou sem venda (`b4670168`, negociação `8ce67585`) passou por três estados: reserva `PENDENTE`, reserva `CONFIRMADA` e `CANCELADO`, com motivo `NEGOCIACAO_SEM_VENDA` e reserva `ENCERRADA`. É o que a especificação pede: o fornecedor vê o temporário e o comprador não.

## 2. Tela de Pedidos do portal (13/12, comprador da Filial)

| Teste | Resultado |
|---|---|
| Lista | 4 pedidos reais pelo proxy `/api/pedidos` |
| Filtro `VENDA_CONCLUIDA` e paginação `page=2&size=3` | Certos |
| Detalhe e histórico | Etapas, valores, peso, origem, destino, frete e histórico corretos. O `0ae0a84f` mostra as 5 versões até `FRETE_SELECIONADO` |
| Destino com data no passado | A tela barra o envio e nada é gravado |
| Destino pelo proxy com cidade vazia, UF `XX`, data passada, campo extra ou cidade com 256 caracteres | 422 |
| Repetir o mesmo destino / enviar outro destino (pedido em `FRETE_SELECIONADO`) | 200 sem versão nova / 409 |
| Comprador da Matriz abrindo pedidos da Filial | Lista vazia; detalhe, histórico e destino dão 404 |
| `/pedidos` sem barra | 301 para `https://…/pedidos/` (corrigido pela Infra no kit-infra#19) |

## 3. Fluxo completo pelo portal (13/12, comprador da Filial)

| Passo | Tela | Resultado |
|---|---|---|
| 1. Nova demanda | Demandas | `6e1b2003`: 1 t de soja, entrega em Anápolis/GO |
| 2. Vitrine | Mercado | Oferta `dfc2b0b8` da Matriz: R$ 100/t, 28 t disponíveis, origem Goiânia/GO, marcada como "Apta" |
| 3. Negociação com compra imediata de 1 t | Mercado | Negociação `ceab40ca`, venda direta |
| 4. Pedido | Pedidos | `f3c7115d`: v1 `CRIADO` com reserva pendente → v2 reserva confirmada (+1,0 s) → v3 `VENDA_CONCLUIDA` (+0,5 s). 1.000 kg, R$ 100,00, carga GRANEL |
| 5. Destino pela tela | Pedidos | Anápolis/GO, entrega em 20/12 → v4 `AGUARDANDO_FRETE` |
| 6. Solicitação de frete | Fretes | A Logística abriu a `d89feeec` 0,45 s depois: 67,5 km, coleta em 14/12 |
| 7. Cotação | Transportadora (`cotar-frete.ps1`) | 201: cotação `361b8fa1` de R$ 150,00, 4 dias úteis, entrega em 18/12 |
| 8. Escolha do frete | Fretes (comparação de cotações) | Escolhida pela tela; a Logística criou a entrega `0f9b652b` em `AGUARDANDO_COLETA` |
| 9. Pedido | Pedidos | v5 `FRETE_SELECIONADO`, 15 min depois do destino, com cotação, preço, prazo, entrega prevista e `entregaId` no detalhe |

## 4. Pendências do fluxo

- **Entrega (`ENTREGUE`):** nenhum pedido chegou a esse estado na AWS. O `f3c7115d` tem coleta prevista para 14/12 e entrega para 18/12, com o relógio da Logística em tempo real. Quando a Logística concluir a entrega, o pedido deve passar a `ENTREGUE`.

## 5. Problemas encontrados e responsáveis

| Problema | Onde | Responsável |
|---|---|---|
| O preço da oferta aparece como "R$ NaN,NaN / t", embora a API do Mercado devolva `preco: 100` | Vitrine e tela da negociação | UX |
| A demanda recém-criada aparece como "Encerrada", embora a API devolva `situacao: AGUARDANDO` | Vitrine | UX |
| Na tela da negociação, o fornecedor aparece como "—" e a abertura como "NaN/NaN/NaN" | Negociação do Mercado | UX |
| Depois da escolha, o aviso diz "Frete escolhida por você" | Comparação de cotações | UX (texto) |
| `GET /api/pedidos/abc` volta 404 do portal; um corpo que não é JSON no destino volta 400 do portal. Nos dois casos a API daria 422 | Proxy do portal | UX (baixa prioridade) |
| O destino "Goiania/AP" foi aceito num pedido de teste: a API valida a UF, mas não confere a cidade com a UF | API de Pedidos | Só registro, porque a ESP não pede essa conferência |
| Os pedidos de teste do QA já têm frete aberto, então a limpeza da #63 precisa começar pela Logística | Ambiente | Logística e Banco |

## 6. Histórico (10/12)

Em 10/12 a situação era outra:

- A tela de Pedidos era um mock.
- O portal não repassava o token para `/api/v1/pedidos`.
- `/pedidos` redirecionava para `:8080`.
- O servidor não tinha pedidos.

O que foi feito para resolver:

- O Banco aplicou a BDSD 019.
- A Negociação gravou o vínculo da oferta.
- O UX ligou as telas à API (UI-UX#24).
- A Infra corrigiu o portal (kit-infra#19).

Mesmo com as listas vazias, a API passou em 95 de 95 verificações nessa rodada.
