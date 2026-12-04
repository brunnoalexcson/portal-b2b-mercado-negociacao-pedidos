# Pedidos no modelo de Banco de Dados

Proposta técnica para a [issue BDSD #5](https://github.com/zzMaverick/BDSD/issues/5). O baseline usado no teste é [DR-BD-002 na revisão `a547975`](https://github.com/zzMaverick/BDSD/tree/a547975188707517ef68bc4df4fa25acf4d6974e), em PostgreSQL 17.6.

| Arquivo | Entrega |
|---|---|
| [`001_estrutura_pedidos.sql`](001_estrutura_pedidos.sql) | Instala as 12 tabelas de Pedidos e a revisão Alembic `0002` sobre o baseline. Aceita um schema `pedidos` ausente ou vazio e recusa uma instalação sobre objetos existentes. Se a role `svc_pedidos` existir, concede os acessos usados pelo serviço. |
| [`002_registrar_venda_publica.sql`](002_registrar_venda_publica.sql) | Cria a operação que registra a venda em `public.pedido`, com o mesmo UUID do pedido interno. A chamada é explícita nesta etapa e respeita as permissões da role que a executa. |

Os nomes numerados são locais. A numeração oficial cabe ao Banco quando decidir o caminho da issue #5. Os dois arquivos aceitam a transação de instalação do BDSD. O primeiro arquivo é para o provisionamento inicial. Uma instalação existente precisa ser tratada com Banco e Infra para preservar o histórico da migração.

## Como reproduzir

Com Docker Desktop aberto, execute nesta pasta da proposta:

```powershell
.\validacao\validar.ps1
```

O roteiro lê os scripts oficiais `01_estrutura.sql` e `02_carga_perfis.sql` na revisão fixada. Para usar uma cópia local dessa revisão, passe `-DiretorioBdsd` com o caminho da pasta. O roteiro instala a proposta em um PostgreSQL 17.6 descartável, sem portas publicadas, e remove apenas esse container ao terminar. A massa de teste roda em uma transação com rollback. O teste usa `svc_pedidos` para confirmar que a operação exige os privilégios de inserção no `public`.

Os casos cobrem venda efetivada, pedido entregue, repetição sem duplicata, UUID já usado com outros dados, temporário e cancelado sem venda, quantidade fracionária ou fora do limite de `INT`, ID incompatível, FK ausente e repetição após criar a referência. A conferência final verifica a revisão `0002` e a preservação das 13 tabelas e dos três perfis do baseline.

## Decisões para concluir a integração

1. **Banco** aprovar o registro híbrido e confirmar as tabelas e os privilégios de `svc_pedidos`. A operação atual requer leitura e inserção em `public.pedido`. A atualização do status público após a primeira gravação precisa de um responsável único.
2. **Banco, Identity e Negociação** confirmar como comprador, fornecedor, produto e negociação passam a existir nas tabelas oficiais com os mesmos UUIDs dos eventos. Uma referência ausente retorna `REFERENCIA_AUSENTE` no ensaio, permitindo repetir quando estiver disponível.
3. **Banco e grupos de negócio** confirmar se `public.pedido.quantidade` deve aceitar casas decimais. A operação recusa quantidades que o tipo `INT` não representa com exatidão. Para adotar `NUMERIC`, a mudança precisa entrar no DDL oficial e ser validada nos contratos que usam a quantidade.
4. **Banco, Pedidos e Logística** alinhar o endereço de destino e quem grava a solicitação de frete. Pedidos guarda cidade e UF. O `public` exige uma referência a um endereço cadastrado para o frete. O UUID da venda permite manter `pedido_id` como chave entre as duas áreas.
5. **Pedidos** ligar o registro ao fluxo confirmado após o aceite do Banco, com reprocessamento persistente para `REFERENCIA_AUSENTE` e `REGISTRO_PUBLICO_INDISPONIVEL`. O segundo resultado permite repetir se uma linha concorrente desaparecer entre a tentativa de inserir e a verificação de conteúdo. Validar via API, Kafka e PostgreSQL o mesmo `pedidoId` desde a reserva até a entrega antes de homologar no RDS.
