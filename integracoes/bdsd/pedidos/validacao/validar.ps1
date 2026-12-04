param([string]$DiretorioBdsd)

$ErrorActionPreference = 'Stop'
$proposta = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$revisaoBdsd = 'a547975188707517ef68bc4df4fa25acf4d6974e'
$container = 'pedidos-bdsd-teste-' + [guid]::NewGuid().ToString('N').Substring(0, 10)
$rotulo = 'validacao-bdsd-pedidos'
$OutputEncoding = [Text.UTF8Encoding]::new($false)

function Ler-Baseline([string]$nome) {
    if ($DiretorioBdsd) {
        return Get-Content -LiteralPath (Join-Path $DiretorioBdsd $nome) -Raw -Encoding UTF8
    }
    $url = "https://raw.githubusercontent.com/zzMaverick/BDSD/$revisaoBdsd/$nome"
    return (Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 20).Content
}

function Executar-Sql([string]$sql, [switch]$EmTransacao) {
    $opcoes = @('-X', '-q', '-v', 'ON_ERROR_STOP=1', '-v', 'pedidos_validacao_descartavel=1')
    if ($EmTransacao) { $opcoes += '-1' }
    $sql | docker exec -i $container psql @opcoes -U postgres -d portal_b2b
    if ($LASTEXITCODE -ne 0) { throw "psql falhou com código $LASTEXITCODE." }
}

$estrutura = Ler-Baseline '01_estrutura.sql'
$perfis = Ler-Baseline '02_carga_perfis.sql'
$instalacao = Get-Content -LiteralPath (Join-Path $proposta '001_estrutura_pedidos.sql') -Raw -Encoding UTF8
$operacao = Get-Content -LiteralPath (Join-Path $proposta '002_registrar_venda_publica.sql') -Raw -Encoding UTF8
$teste = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'testar_registro_publico.sql') -Raw -Encoding UTF8

docker run -d --rm --name $container --network none --label "portalb2b.escopo=$rotulo" `
    -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=portal_b2b postgres:17.6-alpine | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Não foi possível iniciar o PostgreSQL 17.6 descartável.' }

try {
    $limite = (Get-Date).AddSeconds(30)
    do {
        docker exec $container pg_isready -h 127.0.0.1 -U postgres -d portal_b2b | Out-Null
        if ($LASTEXITCODE -eq 0) { break }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $limite)
    if ($LASTEXITCODE -ne 0) { throw 'O PostgreSQL descartável não ficou pronto.' }

    Write-Host 'Aplicando o baseline oficial e as propostas de Pedidos em PostgreSQL 17.6.'
    Executar-Sql $estrutura
    Executar-Sql $perfis
    Executar-Sql 'CREATE ROLE portal_ddl; CREATE ROLE svc_pedidos;'
    Executar-Sql $instalacao -EmTransacao
    Executar-Sql $operacao -EmTransacao
    Executar-Sql $teste

    Executar-Sql @'
DO $conferencia$
BEGIN
    IF (SELECT version_num FROM pedidos.alembic_version) IS DISTINCT FROM '0002' THEN
        RAISE EXCEPTION 'Revisão Alembic inesperada';
    END IF;
    IF (SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public') <> 13
       OR (SELECT count(*) FROM public.perfil) <> 3 THEN
        RAISE EXCEPTION 'A estrutura ou a carga inicial do BDSD mudou';
    END IF;
    IF EXISTS (SELECT 1 FROM pedidos.pedido) OR EXISTS (SELECT 1 FROM public.pedido) THEN
        RAISE EXCEPTION 'Restaram registros da massa de teste';
    END IF;
    RAISE NOTICE 'OK PostgreSQL %, revisão 0002 e baseline oficial preservado', current_setting('server_version');
END
$conferencia$;
'@
} finally {
    $escopo = docker inspect --format '{{ index .Config.Labels "portalb2b.escopo" }}' $container
    if ($escopo -eq $rotulo) { docker stop --time 5 $container | Out-Null }
}
