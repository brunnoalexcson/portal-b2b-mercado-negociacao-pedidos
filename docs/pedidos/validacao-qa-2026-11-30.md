# Validação de Pedidos — 30/11/2026

## Correções entregues

- Exemplos de `produto_cadastrado`, `produto_atualizado` e `fornecimento_criado` completos conforme os produtores, com gerador e requisitos sincronizados (QA #43). Os consumidores continuam aceitando o subconjunto que utilizam.
- Preflight online antes da primeira migração: trava tabelas legadas, recusa dados existentes e falta de acesso, e não confunde linhas ocultas por RLS com tabela vazia. A revisão publicada `0001` permanece intacta. SQL offline é recusado; `alembic current` continua disponível.
- Cliente HTTP e patch revisável para a base atual de UX, com token injetado da sessão, idempotência, status HTTP, indisponibilidade sem fallback ao mock e produto na lista.
- CI executa testes Node e Python com PostgreSQL/Redpanda, além de verificar os contratos publicados. Alterações na documentação de Pedidos e contratos de Mercado também disparam a validação.

## Evidências

- 130 testes Python passaram com PostgreSQL e Redpanda, sem skips; incluem 15 casos de segurança da migração e 23 de contratos.
- 46 testes Node do cliente HTTP passaram, incluindo servidor de teste em loopback.
- 65 testes da base UX com o patch passaram. `git apply --check` validou a aplicação na revisão `ab173f7a0dbd245fe275f4108d21ff2efdb1b961`.
- Na cópia local da interface, lista e detalhe vieram da API. O envio de Anápolis/GO no pedido de demonstração `5b1d03d4-2969-4a73-8326-ae744e2c16c0` mudou para `AGUARDANDO_FRETE`, acrescentou histórico e permaneceu após recarregar.

A integração local usa JWT do emissor de teste, PostgreSQL e Redpanda reais; parceiros são simulados. Não comprova homologação entre grupos na AWS.

## Pendências externas

- UX aplicar/publicar o patch e integrar a sessão real do Identity. A Vercel consultada continua sendo a demonstração com mock. A interface desta revisão ainda carrega apenas as primeiras 100 versões do histórico; a API oferece paginação.
- Banco/Infra decidir o tratamento do schema centralizado legado, preservar/convertê-lo quando necessário e confirmar as migrações nas duas réplicas. O modelo centralizado não deve substituir automaticamente o modelo de Pedidos.
- Infra/Identity disponibilizar JWKS/gateway confiáveis e confirmar tópicos, inclusive `pedido_temporario_solicitado`, para homologação com parceiros reais.
- Os demais relatos QA de Mercado/Negociação pertencem aos responsáveis desses serviços.

Nenhuma issue de outro grupo foi encerrada por esta entrega. Os exemplos e o cliente podem ser enviados a QA/UX como evidências para revalidação.
