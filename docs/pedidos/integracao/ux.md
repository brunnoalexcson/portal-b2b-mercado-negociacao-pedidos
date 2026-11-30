# Integração de Pedidos com UX

Atualizado em 29/11/2026, conforme os retornos nas [issues UX #1](https://github.com/HugoParzival007/portal-b2b-UI-UX/issues/1#issuecomment-7258539137) e [#2](https://github.com/HugoParzival007/portal-b2b-UI-UX/issues/2#issuecomment-7258519451). Contrato atual: [ESP-PED-001 v2.3](../requisitos.md).

## Base e conexão com a API

A base atual publicada por UX é `projeto-final/` na main, revisão consultada `ab173f7a0dbd245fe275f4108d21ff2efdb1b961` (30/11/2026). Lista, detalhe, destino e histórico usam mock na publicação consultada.

Foi preparado um [cliente HTTP e patch aplicável](../../../services/pedidos-service/integracoes/ux/README.md) para conectar as telas de Pedidos. Ele injeta o token contextualizado da sessão, preserva `{status,body}`, erros e idempotência e inclui `produtoNome` na lista. A configuração `portalPedidosConfig.mode='api'` ativa a conexão; sem ela a demo continua no modo mock. Em modo API não há retorno silencioso ao mock em falhas.

Aplicação e publicação do patch permanecem com UX. Login e troca de contexto devem ser integrados com Identity; o seletor visual de perfil da demo não autentica o usuário. O cliente recebe o access token atual por função de sessão e nunca deve receber `demo-*` em produção.

## Gateway, CORS e token

As rotas de Pedidos são relativas ao gateway:

| Operação | Rota |
|---|---|
| Lista | `GET /api/v1/pedidos?status=...&negociacaoId=...&page=1&size=10` |
| Detalhe | `GET /api/v1/pedidos/{pedidoId}` |
| Histórico paginado | `GET /api/v1/pedidos/{pedidoId}/historico?page=1&size=100` |
| Destino | `PUT /api/v1/pedidos/{pedidoId}/destino` |

Preferir frontend e API na mesma origem do gateway: assim não há requisição entre origens nem necessidade de CORS para essas chamadas. A URL pública e a publicação do artefato continuam com Infra, na [issue #3](https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra/issues/3). Não tratar `http://localhost:18107` da demo como endereço do ambiente integrado.

Se a implantação usar origens distintas, Infra e UX devem definir a origem exata e validar o preflight: `GET`, `PUT`, `OPTIONS`; cabeçalhos `Authorization`, `Content-Type`, `Idempotency-Key` e `X-Correlation-Id` quando usado; exposição de `X-Correlation-Id` caso o cliente leia o cabeçalho. O backend atual não configura CORS para origens distintas. Essa opção requer configuração e teste antes do uso.

O token vem de `POST /api/v1/auth/login` e, quando necessário, `POST /api/v1/auth/switch-context` do Identity. Usar o `access_token` que representa a empresa e o escopo selecionados; login sem contexto pode resultar em `403 CONTEXTO_NAO_SELECIONADO`. Para Pedidos: RS256, `iss=identity-service`, `aud=b2b-platform`, `tenant_id`, `active_scope`; seleção em `view_mode=SINGLE`. Pedidos valida o token e não o emite. A URL interna da JWKS é configuração do backend, não o endereço para o frontend obter tokens.

`BUYER` consulta seus pedidos vendidos e informa destino. `SUPPLIER` consulta os pedidos das suas ofertas, incluindo temporários; não informa destino. `TENANT_ADMIN` consulta os dois lados da própria empresa e `PLATFORM_ADMIN` é suporte somente leitura. `CARRIER` recebe 403. A base atual de UX também oferece perfis administrativos; as permissões efetivas dependem das claims do token, validadas pela API.

Erros de Pedidos usam `codigo` e `correlationId`; Identity usa `code` e `correlation_id`. Tratar ambos no cliente conforme o serviço. Nunca reutilizar token demo em produção.

## Nome do produto na lista

Na v2.3, cada item da API-04 inclui **`produtoNome`**, o mesmo snapshot da API-05. Filtros, paginação, campos anteriores e visibilidade permanecem iguais. Não é necessário consultar o detalhe de cada linha para obter o nome do produto. A atualização é aditiva e não exige migração além da revisão `0002` já informada à Infra.

```json
{"items":[{"pedidoId":"32000000-0000-4000-8000-000000000001","negociacaoId":"31000000-0000-4000-8000-000000000001","fornecimentoId":"34000000-0000-4000-8000-000000000001","compradorId":null,"fornecedorId":"a1000000-0000-4000-8000-000000000001","produtoNome":"Milho em grão","status":"CRIADO","valorTotal":600.00,"criadoEm":"2026-11-20T12:00:00.000Z"}],"page":1,"size":10,"total":1}
```

O patch acrescenta `produtoNome` na projeção do mock e na coluna de produto da listagem.

## Nomes das empresas

“F1 — Fornecedor de Rio Verde”, “F2 — Fornecedor de Jataí” e demais nomes da nossa demo são rótulos fictícios associados a IDs fixos. Não vieram de Pedidos nem representam um cadastro real.

As API-04/API-05 devolvem somente `compradorId` e `fornecedorId`. O Identity é responsável pelos dados cadastrais. Na revisão consultada `a763ed5`, o login devolve `available_contexts` com `tenant_id` e `legal_name` das empresas autorizadas ao usuário: isso permite identificar seus próprios contextos, mas não resolve os nomes de todos os fornecedores/compradores de uma transação. `GET /api/v1/auth/me` apenas projeta claims e também não resolve esses nomes.

O evento `empresa_cadastrada` do Identity contém `tenantId` e `legalName`. Usá-lo para uma projeção ou disponibilizar uma consulta autorizada de empresas é uma integração a combinar com Identity; Pedidos ainda não consome esse tópico nem oferece essa consulta. Não acessar diretamente o banco de outro serviço nem supor que um endpoint já existe.

Até esse contrato ser definido, mostrar “Nome da empresa não disponível”, mantendo o ID somente onde for útil para identificação/suporte. Para temporários com `compradorId=null`, mostrar “Sem comprador”. Nomes fictícios devem permanecer identificados como demonstração.

## Frete e resumo financeiro

`valorTotal` é o valor **dos produtos** do pedido, efetivado pela alocação da Negociação. `frete.preco` é o preço informado pela seleção logística, separado. Os contratos consultados não definem pagador, condição CIF/FOB, cobrança ou repasse; pagamento está fora do escopo da v1. Selecionar frete não comprova cobrança.

Exibir “Valor dos produtos” e “Frete selecionado” separadamente. Não somar os dois como “Total a pagar” ou “Total do pedido” enquanto a responsabilidade de cobrança não for acordada com Logística/professor. Em pedido cancelado, apresentar o valor como referência da negociação cancelada, sem afirmar cobrança. Pedidos não emite fatura nem realiza pagamento.

## Comportamentos alinhados e validação final

- Destino dentro do detalhe, somente para BUYER da empresa compradora em `VENDA_CONCLUIDA`. Não mostrar chave de idempotência, versão ou tentativa.
- Link “Pedidos desta negociação” abre a lista com `negociacaoId`; a lista não agrupa automaticamente.
- Cores aprovadas: negociação `neutral`; venda concluída `warn`; aguardando frete e frete selecionado `info`; entregue `ok`; cancelado `bad`.
- Cancelamento mostra motivo, etapa interrompida e seguintes como “Não ocorreu”; não representa cancelamento como conclusão bem-sucedida.
- Pausar atualização automática enquanto o formulário está aberto; remover busca por UUID e ações de download/contato fora do recorte.
- Validar paginação de lista e histórico, inclusive mais de 100 versões; o código atual de UX carrega só a primeira página do histórico.
- Homologar com token/JWKS reais, gateway publicado, duas réplicas prontas e serviços parceiros reais. Mock e testes locais não substituem essa homologação.
