# Pedidos: correção do deploy AWS

Orientação para a equipe de Infra, vinculada à [issue #3](https://github.com/Printf-PedroCardoso/portal-b2b-kit-infra/issues/3). Diagnóstico de 28/11/2026.

## Falha confirmada

A [execução 46190355755](https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/actions/runs/46190355755), do commit `ef2de16`, passou pelos testes com PostgreSQL/Redpanda, credenciais AWS, login no ECR e build/push da imagem. A atualização do contêiner falhou no SSM: `/opt/portal-b2b/.env`, linha 13, foi interpretado como comando, com saída 127.

Na main de Infra `95bef7420f7bb67726ecf29dfc8ef52d35eeeccf`, `scripts/aws-sync-env.sh` gera dotenv, enquanto `scripts/aws-deploy-service.sh` executa esse arquivo com `source`. O patch [corrigir-leitura-env.patch](corrigir-leitura-env.patch) remove essa execução e lê somente `AWS_REGION` e `ECR_REGISTRY`, validando seus formatos. As demais variáveis continuam sendo lidas pelo Docker Compose com `--env-file`.

O patch considera o formato atual gerado pela Infra: região e registry sem aspas. Foi verificado localmente quanto à sintaxe Bash, aplicabilidade à revisão indicada, valores válidos, rejeição de região inválida e ausência de execução de comandos contidos em outras variáveis do dotenv. A aplicação nas EC2 ainda precisa ser feita e validada pela Infra.

## Como aplicar

No checkout do repositório `portal-b2b-kit-infra`, baixe o patch e confira antes de aplicar:

```bash
curl -fL https://raw.githubusercontent.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/main/docs/pedidos/integracao/infra-deploy/corrigir-leitura-env.patch -o /tmp/pedidos-leitura-env.patch
git apply --check /tmp/pedidos-leitura-env.patch
git apply /tmp/pedidos-leitura-env.patch
bash -n scripts/aws-deploy-service.sh
git diff -- scripts/aws-deploy-service.sh
```

Se o patch não aplicar, conferir a versão do script e adaptar a alteração após revisão. Não forçar a aplicação sobre código diferente.

Publicar a alteração no repositório de Infra e distribuir o script corrigido para `/opt/portal-b2b/scripts/aws-deploy-service.sh` **nas duas EC2 de aplicação**, preservando proprietário, permissões e o `.env` existente. Atualizar somente o GitHub não atualiza o script já instalado. Não é necessário compartilhar valores de credenciais na issue.

## Antes de reexecutar o deploy

- Provisionar os cinco tópicos pedidos na issue: `pedido_temporario_solicitado`, `produto_atualizado`, `reserva_estoque_recusada`, `entrega_concluida` e `frete_indisponivel`. Confirmar os 14 tópicos usados por Pedidos, permissões e catálogo de contratos.
- Para uma imagem que inclui a retenção de eventos de frete e tracing, Banco/Infra devem aplicar Alembic até **`0003`**. Executar `python -m alembic upgrade head` com a conexão do responsável pelo DDL e conferir a revisão com `svc_pedidos` antes da implantação. A revisão `0003` apenas acrescenta a tabela de pendências, suas permissões e a coluna de tracing.
- Conferir backup e estrutura do schema existente. A revisão `0002` verifica a estrutura esperada e recusa schema legado incompatível, preservando os dados para conversão acordada. Não apagar tabelas para contornar essa recusa.
- Confirmar acesso ao JWKS do Identity a partir de cada réplica: padrão `http://usuarios-service:8101/.well-known/jwks.json`, `iss=identity-service`, `aud=b2b-platform`. Se o endereço publicado for diferente, configurar `JWKS_URL`.

Combine a aplicação de `0003` e a troca das duas réplicas na mesma janela. A imagem publicada anteriormente exige a revisão exata `0002`, então a prontidão dela ficará indisponível entre a migração e a atualização. Confirme também o endereço do coletor OTLP e o certificado do gateway antes do teste com JWT real.

Depois, reexecutar o workflow **Deploy pedidos-service (AWS Integracao)** no repositório do grupo. Confirmar a mesma imagem nas duas EC2, consultar `/health/ready` do próprio Pedidos em cada réplica e fazer chamada autenticada pela URL pública. A resposta fixa de saúde do gateway não comprova a prontidão do serviço.

Com a implantação validada, executar a homologação conjunta com Negociação, Fornecimento, Logística e Identity.
