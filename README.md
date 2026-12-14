# Portal B2B Distribuído

Projeto da disciplina de Sistemas Distribuídos. Este repositório reúne os serviços de Mercado, Negociação/Leilão e Pedidos do grupo.

## Situação atual

| Serviço | Responsabilidade | Situação |
| --- | --- | --- |
| [Mercado](docs/mercado/) | Calcular oferta × demanda por produto, mostrar a vitrine pelo menor preço, abrir a negociação direta e iniciar leilões em lote quando a demanda supera a oferta. | Especificação ESP-MRC-001 v0.23 no modelo ERS-LLM do QA, com contratos de eventos. Código em `services/mercado-service/`, com 271 testes, demonstração local e deploy na AWS do kit. |
| [Negociação/Leilão](docs/negociacao/) | Conduzir os leilões que o Mercado inicia e as negociações diretas e publicar o resultado para Pedidos e Mercado. | Especificação ESP-NEG-001 v1.15 no modelo ERS-LLM do QA, com contratos de eventos. Código em `services/negociacao-service/`, com 218 testes e 16 de fluxo real, demonstração local, tela web de teste e deploy na AWS do kit. |
| [Pedidos](docs/pedidos/) | Criar o pedido temporário que reserva o estoque na abertura da negociação, efetivar ou cancelar no fechamento e acompanhar destino, frete e entrega. | Especificação ESP-PED-001 v2.4 no modelo ERS-LLM do QA, com contratos de eventos. Código em `services/pedidos-service/`, com 129 testes, demonstração local e deploy na AWS do kit. |

## Fluxo entre Mercado, Negociação e Pedidos

1. **Mercado (`mercado-service`, porta `8105`):** consome eventos de produtos, fornecimentos, estoque e demandas, recalcula o balanço oferta × demanda por produto e expõe a vitrine ordenada pelo menor preço. Quando o comprador escolhe uma oferta, valida a aptidão e o saldo da demanda e publica `modo_negociacao_definido` (`VENDA_DIRETA`, com ou sem `compraImediata`). Quando a demanda supera a oferta, abre sugestão de leilão aos fornecedores, forma o lote com os aceites e publica `leilao_iniciado` (`LEILAO_DIRETO`). Detalhes na [visão geral de Mercado](docs/mercado/README.md).
2. **Negociação e Leilão (`negociacao-service`, porta `8106`):** abre o leilão (`leilao_iniciado`) ou a negociação direta (`modo_negociacao_definido`) e publica um `pedido_temporario_solicitado` por oferta para reservar o estoque antes da disputa. Acompanha o resultado das reservas via `pedido_atualizado`: no leilão, recalcula o lote se alguma oferta for recusada e libera os lances (`ABERTO`), ou encerra como `DESERTO` se nenhuma confirmar; na compra imediata, fecha sozinha ao confirmar a reserva. Conduz os lances do leilão (com sigilo entre compradores e publicação de `lance_realizado`) e as contrapropostas, aceite, recusa e expiração da direta. No encerramento, publica `negociacao_fechada` com o vencedor e o rateio proporcional ao valor das ofertas (`alocacoes`) para Pedidos e Mercado. Detalhes na [visão geral de Negociação e Leilão](docs/negociacao/README.md).
3. **Pedidos (`pedidos-service`, porta `8107`):** ao receber `pedido_temporario_solicitado`, cria um pedido temporário (`CRIADO`, sem comprador) para cada oferta e publica `pedido_criado` para o Fornecimento reservar o estoque, repassando o resultado da reserva em `pedido_atualizado`. No fechamento (`negociacao_fechada`), efetiva os pedidos alocados como `VENDA_CONCLUIDA` (baixa do estoque) e cancela os demais (`CANCELADO`, liberação do estoque). Após a venda, recebe o destino de entrega informado pelo comprador (`AGUARDANDO_FRETE`), acompanha a cotação e seleção do frete com a Logística (`FRETE_SELECIONADO`) e conclui na entrega (`ENTREGUE`). Detalhes na [visão geral de Pedidos](docs/pedidos/README.md).

Os três serviços foram validados individualmente (com FastAPI, PostgreSQL 16, Redpanda, Nginx, emissor JWKS e duas réplicas por serviço) e em conjunto no Compose do kit ([relatório do teste integrado](services/negociacao-service/validacao/relatorio-integrado.md)).

## Estrutura

```text
.
├── docs/
│   ├── mercado/
│   │   ├── README.md
│   │   ├── requisitos.md
│   │   └── contratos/
│   ├── negociacao/
│   │   ├── README.md
│   │   ├── requisitos.md
│   │   ├── contratos/
│   │   └── telas/
│   └── pedidos/
│       ├── README.md
│       ├── requisitos.md
│       ├── contratos/
│       └── integracao/
└── services/
    ├── mercado-service/
    │   ├── app/
    │   ├── demo/
    │   ├── migracoes/
    │   ├── tests/
    │   ├── compose.demo.yml
    │   └── compose.mercado.yml
    ├── negociacao-service/
    │   ├── app/
    │   ├── demo/
    │   ├── tests/
    │   ├── validacao/
    │   ├── compose.demo.yml
    │   └── compose.negociacao.yml
    └── pedidos-service/
        ├── app/
        ├── demo/
        ├── migracoes/
        ├── tests/
        ├── validacao/
        ├── compose.demo.yml
        └── compose.pedidos.yml
```

Cada serviço segue a mesma convenção: código em `services/<serviço>-service/` e documentação em `docs/<serviço>/`, com `README.md`, `requisitos.md` (especificação) e `contratos/` (schema e exemplo de cada tópico).

## Executar as demonstrações

Cada serviço possui sua própria stack Docker de demonstração com PostgreSQL 16, Redpanda, emissor de tokens RS256/JWKS, duas réplicas e gateway Nginx:

- **Mercado** (`http://localhost:18105/docs` — guia em [`services/mercado-service/README.md`](services/mercado-service/README.md)):
  ```bash
  cd services/mercado-service
  docker compose -f compose.demo.yml up -d --build gateway console
  docker compose -f compose.demo.yml run --build --rm --no-deps teste
  ```
- **Negociação e Leilão** (`http://localhost:18106/docs`, tela web em `http://localhost:18108` e roteiro `./demo/apresentar.sh` — guia em [`services/negociacao-service/README.md`](services/negociacao-service/README.md)):
  ```bash
  cd services/negociacao-service
  docker compose -f compose.demo.yml up -d --build --wait gateway console
  docker compose -f compose.demo.yml run --build --rm --no-deps teste
  ```
- **Pedidos** (`http://localhost:18107/docs` e roteiro `.\apresentar` — guia em [`services/pedidos-service/README.md`](services/pedidos-service/README.md)):
  ```bash
  cd services/pedidos-service
  docker compose -f compose.demo.yml up -d --build gateway console
  docker compose -f compose.demo.yml run --build --rm --no-deps teste
  ```

## Documentação

**Documento de requisitos:** as três especificações abaixo formam o documento de requisitos do grupo, sem um arquivo consolidado à parte (decisão da issue #42): [ESP-MRC-001](docs/mercado/requisitos.md) (Mercado), [ESP-NEG-001](docs/negociacao/requisitos.md) (Negociação e Leilão) e [ESP-PED-001](docs/pedidos/requisitos.md) (Pedidos). Cada uma segue o modelo ERS-LLM do QA, com requisitos, regras de negócio, critérios de aceitação, contratos e decisões.

- [Relatório técnico do grupo](docs/relatorio-tecnico.md): arquitetura, decisões (ADRs), testes, limitações e pendências dos três serviços.
- [Mercado: visão geral, fronteiras e pendências](docs/mercado/README.md) — [ESP-MRC-001 v0.23](docs/mercado/requisitos.md), [contratos de eventos](docs/mercado/contratos/) e [guia de execução](services/mercado-service/README.md)
- [Negociação e Leilão: visão geral, fronteiras e pendências](docs/negociacao/README.md) — [ESP-NEG-001 v1.15](docs/negociacao/requisitos.md), [contratos de eventos](docs/negociacao/contratos/), [guia de execução](services/negociacao-service/README.md), [validação operacional](services/negociacao-service/validacao/relatorio-operacional.md) e [teste integrado no kit](services/negociacao-service/validacao/relatorio-integrado.md)
- [Pedidos: visão geral, fronteiras e pendências](docs/pedidos/README.md) — [ESP-PED-001 v2.4](docs/pedidos/requisitos.md), [contratos de eventos](docs/pedidos/contratos/) e [guia de execução](services/pedidos-service/README.md)
