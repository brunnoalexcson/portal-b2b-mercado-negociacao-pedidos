# Envia, como transportadora, uma cotacao para a solicitacao de frete de um pedido (fluxo de teste na AWS).
# A senha e digitada por voce (entrada oculta) e fica so na memoria.
param(
  [string]$Solicitacao = 'd89feeec-4a1b-4a82-b4b9-f38c00a50675',   # frete do pedido f3c7115d
  [string]$Email = 'transportador@b2b.com',
  [decimal]$Valor = 150,
  [string]$Entrega = '2026-12-18',
  [string]$ValidaAte = '2026-12-14'
)
$ErrorActionPreference = 'Stop'
$Base = 'https://portal-b2b.printf-pedro.com.br'
Add-Type -AssemblyName System.Net.Http
$http = New-Object System.Net.Http.HttpClient
$http.DefaultRequestHeaders.UserAgent.ParseAdd('testes-manuais-pedidos/1.0')

function Invoke-Api($Method, $Path, $Token, $Body) {
  $req = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::new($Method)), ($Base + $Path)
  if ($Token) { $req.Headers.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue 'Bearer', $Token }
  if ($null -ne $Body) { $req.Content = New-Object System.Net.Http.StringContent $Body, ([Text.Encoding]::UTF8), 'application/json' }
  $r = $http.SendAsync($req).GetAwaiter().GetResult()
  $txt = $r.Content.ReadAsStringAsync().GetAwaiter().GetResult()
  $json = $null; try { $json = $txt | ConvertFrom-Json } catch {}
  [pscustomobject]@{ status = [int]$r.StatusCode; body = $json; raw = $txt }
}

$s = Read-Host "Senha de $Email" -AsSecureString
$b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
try { $senha = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
$login = Invoke-Api 'POST' '/api/v1/auth/login' $null (@{ email = $Email; password = $senha } | ConvertTo-Json -Compress)
$senha = $null
if ($login.status -ne 200) { throw "login -> $($login.status) $($login.body.code)" }

$ctx = @($login.body.available_contexts) | Where-Object { @($_.available_scopes) -contains 'CARRIER' } | Select-Object -First 1
if (-not $ctx) { throw "a conta $Email nao tem escopo CARRIER" }
$sw = Invoke-Api 'POST' '/api/v1/auth/switch-context' $login.body.access_token (@{ view_mode = 'SINGLE'; target_scope = 'CARRIER'; target_tenant_id = $ctx.tenant_id } | ConvertTo-Json -Compress)
if ($sw.status -ne 200) { throw "switch-context -> $($sw.status) $($sw.body.code)" }
$t = $sw.body.access_token
Write-Host "Transportadora: $($ctx.legal_name)"

$cargas = Invoke-Api 'GET' '/api/v1/transportadoras/solicitacoes?page=1&size=50' $t
$c = @($cargas.body.items) | Where-Object { $_.id -eq $Solicitacao }
if (-not $c) { Write-Host "Solicitacao $Solicitacao nao aparece para esta transportadora (lista: $($cargas.status))."; $cargas.raw.Substring(0, [Math]::Min(800, $cargas.raw.Length)); exit 1 }
Write-Host "Carga: $($c.produto_nome) $($c.origem_cidade)/$($c.origem_uf) -> $($c.destino_cidade)/$($c.destino_uf), situacao $($c.situacao), pode_cotar=$($c.pode_cotar)"

$corpo = @{ valor = $Valor; dataEntregaPrevista = $Entrega; validaAte = $ValidaAte } | ConvertTo-Json -Compress
$r = Invoke-Api 'POST' "/api/v1/transportadoras/solicitacoes/$Solicitacao/cotacoes" $t $corpo
Write-Host "POST cotacao -> $($r.status)"
$r.raw
