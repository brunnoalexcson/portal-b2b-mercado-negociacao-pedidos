# Banco do BDSD para a demo e o CI

Cópia dos arquivos do repositório do grupo de Banco ([zzMaverick/BDSD](https://github.com/zzMaverick/BDSD), branch `main`, commit `6532bbb`). O Pedidos não cria nem altera tabelas: na AWS, quem aplica é o workflow do BDSD.

| Arquivo | Origem |
|---|---|
| `01_estrutura.sql` | baseline DR-BD-002 (`01_estrutura.sql`) |
| `02_permissoes_svc_pedidos.sql` | nosso; espelha o `01_roles_e_permissoes.sql` do kit para `svc_pedidos` |
| `migrations/005_pedidos.sql` | BDSD `migrations/005_pedidos.sql` |
| `migrations/008_fornecimentos.sql` | BDSD `migrations/008_fornecimentos.sql` (vínculo oferta → fornecimento da negociação) |
| `migrations/009_pedido_temporario.sql` | BDSD `migrations/009_pedido_temporario.sql` |
| `migrations/012_produto_detalhe.sql` | BDSD `migrations/012_produto_detalhe.sql` (peso unitário) |

Ordem de aplicação, como superusuário e com `ON_ERROR_STOP=1`: os `*.sql` desta pasta em ordem alfabética e depois `migrations/*.sql` em ordem. As roles `portal_ddl` e `svc_pedidos` precisam existir antes (na demo, `demo/init.sql`). Quando o BDSD mudar esses arquivos, copie de novo e rode a suíte.
