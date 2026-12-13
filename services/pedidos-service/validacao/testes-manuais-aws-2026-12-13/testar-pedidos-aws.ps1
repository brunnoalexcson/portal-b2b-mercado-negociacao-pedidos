# Testes manuais da API de Pedidos (lista devolve pedidoId) na AWS (portal-b2b.printf-pedro.com.br).
# A senha e digitada por voce (entrada oculta). Token e senha ficam so na memoria: o arquivo de saida
# guarda status HTTP e corpos das respostas da API de Pedidos, nunca respostas de login.
param(
  [string[]]$Personas = @('vendedor@b2b.com', 'administrador@b2b.com', 'transportador@b2b.com', 'comprador@b2b.com'),
  [string]$Saida = "$PSScriptRoot\resultados-pedidos-aws-$(Get-Date -Format yyyy-MM-dd).json",
  [switch]$SemDestino,
  [switch]$GravarDestino   # grava destino num pedido VENDA_CONCLUIDA (abre frete na Logistica; nao tem volta)
)
$ErrorActionPreference = 'Stop'
$Base = 'https://portal-b2b.printf-pedro.com.br'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Net.Http
$http = New-Object System.Net.Http.HttpClient
$http.Timeout = [TimeSpan]::FromSeconds(30)
$http.DefaultRequestHeaders.UserAgent.ParseAdd('testes-manuais-pedidos/1.0')  # a borda devolve 403 sem User-Agent
$res = New-Object System.Collections.ArrayList
$ctxs = New-Object System.Collections.ArrayList   # { persona, tenant, nome, scope, ids, itens }
$sessoes = @{}   # email -> @{ token; atual } (o switch-context revoga o token anterior da mesma conta)

function Get-Token($x) {
  $s = $sessoes[$x.persona]
  if ($s.atual -ne $x.nome) {
    $sw = Invoke-Api 'POST' '/api/v1/auth/switch-context' $s.token (@{ view_mode = 'SINGLE'; target_scope = $x.scope; target_tenant_id = $x.tenant } | ConvertTo-Json -Compress)
    if ($sw.status -ne 200 -or -not $sw.body.access_token) { throw "switch-context $($x.nome) -> $($sw.status) $($sw.body.code)" }
    $s.token = $sw.body.access_token; $s.atual = $x.nome
  }
  $s.token
}

function Invoke-Api($Method, $Path, $Token, $Body, $Headers) {
  $req = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::new($Method)), ($Base + $Path)
  if ($Token) { $req.Headers.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue 'Bearer', $Token }
  if ($Headers) { foreach ($k in $Headers.Keys) { [void]$req.Headers.TryAddWithoutValidation($k, $Headers[$k]) } }
  if ($null -ne $Body) { $req.Content = New-Object System.Net.Http.StringContent $Body, ([Text.Encoding]::UTF8), 'application/json' }
  $r = $http.SendAsync($req).GetAwaiter().GetResult()
  $txt = $r.Content.ReadAsStringAsync().GetAwaiter().GetResult()
  $json = $null; try { $json = $txt | ConvertFrom-Json } catch {}
  $raw = if ($null -eq $json -and $txt) { $txt.Substring(0, [Math]::Min(300, $txt.Length)) } else { $null }
  [pscustomobject]@{ status = [int]$r.StatusCode; body = $json; raw = $raw }
}

function Add-Teste($Ctx, $Teste, $Esperado, $Method, $Path, $Token, $Body, $Headers) {
  $r = Invoke-Api $Method $Path $Token $Body $Headers
  $ok = ($Esperado -split '\|') -contains [string]$r.status
  [void]$res.Add([pscustomobject]@{ contexto = $Ctx; teste = $Teste; esperado = $Esperado; metodo = $Method; path = $Path;
      envio = $Body; status = $r.status; ok = $ok; body = $r.body; raw = $r.raw })
  '{0,-4} {1,-38} {2,-44} esperado {3,-8} obtido {4}' -f ($(if ($ok) { 'OK' } else { 'FALHA' })), $Ctx, $Teste, $Esperado, $r.status | Write-Host
  $r
}

function Get-Senha($Email) {
  $s = Read-Host "Senha de $Email (Enter vazio pula esta persona)" -AsSecureString
  $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
  try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

# ---------------------------------------------------------------- login e contextos
foreach ($email in $Personas) {
  $senha = Get-Senha $email
  if (-not $senha) { Write-Host "pulando $email"; continue }
  $login = Invoke-Api 'POST' '/api/v1/auth/login' $null (@{ email = $email; password = $senha } | ConvertTo-Json -Compress)
  $senha = $null
  if ($login.status -ne 200) {
    [void]$res.Add([pscustomobject]@{ contexto = $email; teste = 'login'; status = $login.status; ok = $false; body = $login.body })
    Write-Host "FALHA login $email -> $($login.status)"; continue
  }
  $tokLogin = $login.body.access_token
  $disp = @($login.body.available_contexts)
  [void]$res.Add([pscustomobject]@{ contexto = $email; teste = 'login'; status = 200; ok = $true
      body = [pscustomobject]@{ campos = @($login.body.PSObject.Properties.Name); contextos = @($disp | Select-Object * -ExcludeProperty *token*) } })
  if ($tokLogin) { [void](Add-Teste $email 'lista com token sem contexto' '403' 'GET' '/api/v1/pedidos' $tokLogin) }
  $sessoes[$email] = @{ token = $tokLogin; atual = $null }
  foreach ($c in $disp) {
    foreach ($sc in @($c.available_scopes)) {
      $x = [pscustomobject]@{ persona = $email; tenant = $c.tenant_id; nome = "$email/$($c.legal_name)/$sc"; scope = $sc; ids = @(); itens = @() }
      try { [void](Get-Token $x); [void]$ctxs.Add($x); [void]$res.Add([pscustomobject]@{ contexto = $x.nome; teste = 'switch-context'; status = 200; ok = $true }) }
      catch { [void]$res.Add([pscustomobject]@{ contexto = $x.nome; teste = 'switch-context'; ok = $false; raw = "$_" }); Write-Host "FALHA $_" }
    }
  }
}

# ---------------------------------------------------------------- testes por contexto
$STATUS = 'CRIADO', 'VENDA_CONCLUIDA', 'AGUARDANDO_FRETE', 'FRETE_SELECIONADO', 'ENTREGUE', 'CANCELADO'
foreach ($x in $ctxs) {
  $t = Get-Token $x; $n = $x.nome
  if ($x.scope -eq 'CARRIER') {
    [void](Add-Teste $n 'lista (transportadora)' '403' 'GET' '/api/v1/pedidos' $t)
    [void](Add-Teste $n 'detalhe (transportadora)' '403' 'GET' "/api/v1/pedidos/$([guid]::NewGuid())" $t)
    continue
  }
  $l = Add-Teste $n 'lista size=100' '200' 'GET' '/api/v1/pedidos?page=1&size=100' $t
  if ($l.status -eq 200) { $x.itens = @($l.body.items); $x.ids = @($l.body.items | ForEach-Object { $_.pedidoId } | Where-Object { $_ }) }
  foreach ($s in $STATUS) { [void](Add-Teste $n "filtro status=$s" '200' 'GET' "/api/v1/pedidos?status=$s&size=100" $t) }
  [void](Add-Teste $n 'filtro status invalido' '422' 'GET' '/api/v1/pedidos?status=XYZ' $t)
  [void](Add-Teste $n 'paginacao page=1 size=1' '200' 'GET' '/api/v1/pedidos?page=1&size=1' $t)
  [void](Add-Teste $n 'paginacao page=2 size=1' '200' 'GET' '/api/v1/pedidos?page=2&size=1' $t)
  [void](Add-Teste $n 'paginacao size=101' '422' 'GET' '/api/v1/pedidos?size=101' $t)
  [void](Add-Teste $n 'paginacao page=0' '422' 'GET' '/api/v1/pedidos?page=0' $t)
  [void](Add-Teste $n 'ID invalido' '422' 'GET' '/api/v1/pedidos/abc' $t)
  [void](Add-Teste $n 'ID inexistente' '404' 'GET' "/api/v1/pedidos/$([guid]::NewGuid())" $t)
  foreach ($id in ($x.ids | Select-Object -First 30)) {
    [void](Add-Teste $n "detalhe $id" '200' 'GET' "/api/v1/pedidos/$id" $t)
    [void](Add-Teste $n "historico $id" '200' 'GET' "/api/v1/pedidos/$id/historico?size=100" $t)
  }
  if ($x.scope -ne 'BUYER') {
    [void](Add-Teste $n 'destino por nao-comprador (id aleatorio)' '403' 'PUT' "/api/v1/pedidos/$([guid]::NewGuid())/destino" $t '{"cidade":"Anapolis","uf":"GO"}')
  }
}

# ---------------------------------------------------------------- sessao invalida
[void](Add-Teste 'sem login' 'lista sem token' '401' 'GET' '/api/v1/pedidos' $null)
$alg = $ctxs | Select-Object -First 1
if ($alg) {
  $tk = Get-Token $alg; $adulterado = $tk.Substring(0, $tk.Length - 6) + ($(if ($tk.EndsWith('AAAAAA')) { 'BBBBBB' } else { 'AAAAAA' }))
  [void](Add-Teste 'token adulterado' 'lista com assinatura invalida' '401' 'GET' '/api/v1/pedidos' $adulterado)
}

# ---------------------------------------------------------------- pedido de outra empresa
$leitores = @($ctxs | Where-Object { $_.scope -ne 'CARRIER' })
foreach ($a in $leitores) {
  foreach ($b in $leitores) {
    if ($a.tenant -eq $b.tenant) { continue }
    $alheio = $a.ids | Where-Object { $b.ids -notcontains $_ } | Select-Object -First 2
    foreach ($id in $alheio) { [void](Add-Teste $b.nome "detalhe de pedido de outra empresa $id" '404' 'GET' "/api/v1/pedidos/$id" (Get-Token $b)) }
  }
}

# ---------------------------------------------------------------- destino (API-07)
# Sem -GravarDestino nada e gravado: validacao (422), outra empresa (404), perfil (403), data passada (422) e
# repeticao/troca em pedido que ja tem destino (200 sem versao nova / 409) nao mudam o pedido.
function Find-Pedido($Status) {
  foreach ($c in ($ctxs | Where-Object { $_.scope -eq 'BUYER' })) {
    $p = $c.itens | Where-Object { $Status -contains $_.status } | Select-Object -First 1
    if ($p) { return [pscustomobject]@{ ctx = $c; id = $p.pedidoId } }
  }
}
if (-not $SemDestino) {
  $venda = Find-Pedido @('VENDA_CONCLUIDA')
  $comDest = Find-Pedido @('AGUARDANDO_FRETE', 'FRETE_SELECIONADO', 'ENTREGUE')
  $cancelado = Find-Pedido @('CANCELADO')
  $qualquer = @($venda, $comDest, $cancelado) | Where-Object { $_ } | Select-Object -First 1
  if (-not $qualquer) {
    [void]$res.Add([pscustomobject]@{ contexto = 'destino'; teste = 'comprador sem pedido para testar destino'; ok = $null })
    Write-Host 'destino: comprador sem pedido'
  } else {
    $u = "/api/v1/pedidos/$($qualquer.id)/destino"; $dono = $qualquer.ctx; $n = $dono.nome
    [void](Add-Teste $n 'destino cidade vazia' '422' 'PUT' $u (Get-Token $dono) '{"cidade":"","uf":"GO"}')
    [void](Add-Teste $n 'destino UF invalida' '422' 'PUT' $u (Get-Token $dono) '{"cidade":"Anapolis","uf":"XX"}')
    [void](Add-Teste $n 'destino campo fora do contrato' '422' 'PUT' $u (Get-Token $dono) '{"cidade":"Anapolis","uf":"GO","cep":"75000000"}')
    [void](Add-Teste $n 'destino sem corpo JSON' '422' 'PUT' $u (Get-Token $dono) 'x')
    foreach ($o in ($ctxs | Where-Object { $_.tenant -ne $dono.tenant -and $_.scope -eq 'BUYER' })) {
      [void](Add-Teste $o.nome 'destino em pedido de outra empresa' '404' 'PUT' $u (Get-Token $o) '{"cidade":"Anapolis","uf":"GO"}')
    }
    foreach ($o in ($ctxs | Where-Object { $_.scope -in 'SUPPLIER', 'TENANT_ADMIN' })) {
      [void](Add-Teste $o.nome 'destino por vendedor/admin' '403' 'PUT' $u (Get-Token $o) '{"cidade":"Anapolis","uf":"GO"}')
    }
  }
  if ($cancelado) {
    [void](Add-Teste $cancelado.ctx.nome 'destino em pedido CANCELADO' '409' 'PUT' "/api/v1/pedidos/$($cancelado.id)/destino" (Get-Token $cancelado.ctx) '{"cidade":"Anapolis","uf":"GO"}')
  }
  if ($venda) {
    [void](Add-Teste $venda.ctx.nome 'destino data no passado' '422' 'PUT' "/api/v1/pedidos/$($venda.id)/destino" (Get-Token $venda.ctx) '{"cidade":"Anapolis","uf":"GO","dataEntregaDesejada":"2026-01-10"}')
  }
  if ($comDest) {
    $t = Get-Token $comDest.ctx; $n = $comDest.ctx.nome; $id = $comDest.id
    $d = (Invoke-Api 'GET' "/api/v1/pedidos/$id" $t).body
    $mesmo = @{ cidade = $d.destino.cidade; uf = $d.destino.uf }
    if ($d.dataEntregaDesejada) { $mesmo.dataEntregaDesejada = $d.dataEntregaDesejada }
    $h0 = (Invoke-Api 'GET' "/api/v1/pedidos/$id/historico?size=100" $t).body.total
    [void](Add-Teste $n "destino repetido em pedido $($d.status) (mesmo corpo)" '200' 'PUT' "/api/v1/pedidos/$id/destino" $t ($mesmo | ConvertTo-Json -Compress))
    $h1 = (Invoke-Api 'GET' "/api/v1/pedidos/$id/historico?size=100" $t).body.total
    $outra = if ($d.destino.cidade -eq 'Goiania') { 'Anapolis' } else { 'Goiania' }
    [void](Add-Teste $n 'destino diferente depois' '409' 'PUT' "/api/v1/pedidos/$id/destino" $t ('{"cidade":"' + $outra + '","uf":"GO"}'))
    [void]$res.Add([pscustomobject]@{ contexto = $n; teste = 'versoes no historico antes/depois da repeticao'; esperado = 'iguais'
        ok = ($h0 -eq $h1); body = @($h0, $h1) })
  }
  if ($venda -and $GravarDestino) {
    $t = Get-Token $venda.ctx; $n = $venda.ctx.nome; $u = "/api/v1/pedidos/$($venda.id)/destino"
    $corpo = '{"cidade":"Anapolis","uf":"GO","dataEntregaDesejada":"' + (Get-Date).AddDays(10).ToString('yyyy-MM-dd') + '"}'
    $h0 = (Invoke-Api 'GET' "/api/v1/pedidos/$($venda.id)/historico?size=100" $t).body.total
    [void](Add-Teste $n 'destino valido' '200' 'PUT' $u $t $corpo @{ 'Idempotency-Key' = "teste-manual-$([guid]::NewGuid())" })
    $h1 = (Invoke-Api 'GET' "/api/v1/pedidos/$($venda.id)/historico?size=100" $t).body.total
    [void](Add-Teste $n 'destino repetido (mesmo corpo)' '200' 'PUT' $u $t $corpo)
    $h2 = (Invoke-Api 'GET' "/api/v1/pedidos/$($venda.id)/historico?size=100" $t).body.total
    [void](Add-Teste $n 'destino diferente depois' '409' 'PUT' $u $t '{"cidade":"Goiania","uf":"GO"}')
    [void]$res.Add([pscustomobject]@{ contexto = $n; teste = 'versoes no historico antes/depois/repeticao'; body = @($h0, $h1, $h2) })
  }
}

$ctxResumo = $ctxs | Select-Object persona, tenant, nome, scope, @{ n = 'qtdPedidos'; e = { @($_.ids).Count } }
@{ executadoEm = (Get-Date).ToString('o'); contextos = $ctxResumo; resultados = $res } | ConvertTo-Json -Depth 15 |
  Out-File -FilePath $Saida -Encoding utf8
Write-Host "`nResultado salvo em $Saida (sem tokens nem senhas)."
