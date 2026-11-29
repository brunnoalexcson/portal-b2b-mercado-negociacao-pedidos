# Telas de Negociação: proposta para a UX/UI

Imagens da tela de teste do `negociacao-service`, feita sobre o CSS do `projeto-final` do grupo de UX/UI (revisão `dd56aa5`). Mostram como esperamos que as telas de leilão e de venda direta fiquem, com os dados vindos da API real.

| Imagem | O que mostra |
|---|---|
| [1-lista](1-lista.png) | Lista com filtro por modo e situação |
| [2-venda-direta](2-venda-direta.png) | Venda direta vista pelo fornecedor: prazo de resposta, etapas, propostas e ações |
| [3-leilao-aberto](3-leilao-aberto.png) | Leilão aberto: lances com sigilo, ofertas do lote, próximo lance mínimo e escolha da demanda atendida |
| [4-leilao-encerrado](4-leilao-encerrado.png) | Leilão encerrado com vencedor e o botão para os pedidos da negociação |
| [5-controles-do-demo](5-controles-do-demo.png) | Gaveta que simula o Mercado e o Pedidos. Não faz parte da tela do usuário |
| [6-celular](6-celular.png) | Leilão aberto em tela estreita |

## Diferenças em relação à tela de negociação do mock

O mock compara propostas de três fornecedores e permite escolher um. O serviço tem dois modos diferentes:

- **Venda direta:** um comprador e um fornecedor alternam contrapropostas até um aceitar ou recusar.
- **Leilão:** os compradores dão lances pelo lote inteiro, e vence o maior em `dataFim`.

Os botões seguem `acoesPermitidas`; quando uma ação não está disponível, a tela diz o motivo.

## Demanda no lance e link para os pedidos

- No leilão, o comprador escolhe a demanda atendida, e a tela envia o `demandaId` com o lance. As demandas das imagens são fictícias; na integração vêm do serviço de Demanda.
- Com a venda fechada, o botão "Pedidos desta negociação" deve abrir `/pedidos?negociacaoId={negociacaoId}`. Na demonstração ele só mostra um aviso.

## O que a tela precisa e a API de Negociação não devolve

Nas imagens, estes dados são rótulos da demonstração:

- nome do produto e unidade de medida (a API devolve `produtoId` e a quantidade);
- nome das empresas (`compradorId`, `fornecedorId`);
- o rateio do lance vencedor entre as ofertas, que só sai no evento `negociacao_fechada`;
- o `pedidoId` gerado; por isso o link para a tela de Pedidos usa o `negociacaoId`.
