# Cliente HTTP do Mercado para UX

`mercado-http.mjs` é o mesmo transporte do `services/pedidos-service/integracoes/ux/pedidos-http.mjs` e do `services/negociacao-service/integracoes/ux/negociacao-http.mjs`, restrito às rotas de `/api/v1/mercado`.

Ele substitui o `request()` do mock em memória do portal (`createMercadoApi`, em `projeto-final/public/js/mercado.js` de `HugoParzival007/portal-b2b-UI-UX`). A interface é a mesma, `request(method, url, { headers, body })` devolvendo `{status, body}`, então as telas não mudam.

Para usar no portal, copie o arquivo para `projeto-final/public/js/` e crie o cliente:

```js
import { createMercadoHttp } from './mercado-http.mjs';

const http = createMercadoHttp({
  baseUrl: '', // mesma origem; ou origem/prefixo do gateway, sem /api/v1/mercado
  getToken: async () => obterAccessTokenDaSessaoAtual(),
});
const { status, body } = await http.request('GET', `/api/v1/mercado/produtos/${produtoId}/balanco`);
```

`obterAccessTokenDaSessaoAtual` é um ponto de integração do portal: o token do Identity depois do `switch-context`, com `view_mode = SINGLE`, a empresa e o perfil (`BUYER` ou `SUPPLIER`).

Comportamento do transporte:
- sem token, a requisição sai sem `Authorization` e a API responde 401;
- cookies não são enviados e redirecionamentos são recusados;
- falha de transporte, de token ou timeout (10 s) vira 503 `DEPENDENCIA_INDISPONIVEL`, sem dados fictícios.

Se o portal repassar as chamadas pelo próprio servidor (como já faz com `/api/demandas` e `/api/logistica` no `auth-proxy.mjs`), o repasse deve mandar só as rotas abaixo.

| Tela | API | Rota | Perfil | Query ou corpo |
|---|---|---|---|---|
| Balanço do produto | API-04 | `GET /api/v1/mercado/produtos/{produtoId}/balanco` | Comprador e fornecedor | nenhuma |
| Vitrine | API-05 | `GET /api/v1/mercado/produtos/{produtoId}/ofertas` | Comprador e fornecedor | `page`, `size`; `demandaId` só para o comprador (traz o `apta` de cada oferta) |
| Sua demanda | API-06 | `GET /api/v1/mercado/demandas/{demandaId}` | Comprador dono | nenhuma |
| Abrir negociação direta | API-07 | `POST /api/v1/mercado/negociacoes` | Comprador | `{"demandaId": "…", "fornecimentoId": "…", "quantidade": 10, "compraImediata": false}` e `Idempotency-Key` |
| Negociações do Mercado | API-08 | `GET /api/v1/mercado/negociacoes` | Comprador e fornecedor | `page`, `size`, `modo` (`VENDA_DIRETA` ou `LEILAO_DIRETO`), `situacao` (`ABERTA`, `CONCLUIDA` ou `SEM_ACORDO`) |
| Formação original | API-09 | `GET /api/v1/mercado/negociacoes/{negociacaoId}` | Comprador e fornecedor | nenhuma |
| Sugestões de leilão | API-10 | `GET /api/v1/mercado/sugestoes-leilao` | Fornecedor | `page`, `size` |
| Entrar no lote | API-11 | `POST /api/v1/mercado/sugestoes-leilao/{sugestaoId}/aceites` | Fornecedor | `{"fornecimentoId": "…", "quantidade": 20, "duracaoLeilaoHoras": 24}` (duração opcional, só no primeiro aceite, de 1 a 999999) e `Idempotency-Key` |
| Alterar quantidade no lote | API-12 | `PUT /api/v1/mercado/sugestoes-leilao/{sugestaoId}/aceites/{fornecimentoId}` | Fornecedor | `{"quantidade": 15}` |
| Sair do lote | API-13 | `DELETE /api/v1/mercado/sugestoes-leilao/{sugestaoId}/aceites/{fornecimentoId}` | Fornecedor | sem corpo; responde 204 |

Regras para as telas:
- **Quantidades são inteiras.** Quantidade fracionária responde 422 `VALIDACAO_INVALIDA`.
- **`Idempotency-Key`:** de 1 a 128 caracteres de `[A-Za-z0-9._-]`. Repetir a chave com o mesmo corpo devolve a mesma resposta; com outro corpo, 409 `IDEMPOTENCIA_CONFLITO`.
- **Erros:** vêm em RFC 7807 (`application/problem+json`), com `codigo` e `detail` prontos para mostrar.
- **`apta`:** a API devolve só `true` ou `false`. O motivo de "não apta" que a tela mostra é calculado no portal.
- **Dado recém-criado:** o Mercado recebe produtos, ofertas e demandas por evento, em poucos segundos. Logo depois de criar uma demanda ou oferta, a API pode responder `404 DEMANDA_NAO_ENCONTRADA` ou `422 OFERTA_INDISPONIVEL`. Nesses dois casos, repita a chamada algumas vezes (por exemplo, 3 vezes com 1 s de pausa) antes de mostrar o erro (ESP-MRC-001, §7.3).

O cliente cobre só o que vem do Mercado. A tela do Mercado no portal também usa três dados que vêm de outros serviços, e que hoje estão fixos no `mercado.js`. Eles precisam vir das APIs certas para a tela deixar de ser simulação:

| Dado na tela | Hoje no `mercado.js` | De onde deve vir |
|---|---|---|
| Lista de produtos do seletor | Constante `PRODUTOS` | Serviço de Produtos |
| "Sua demanda" do comprador | `demandasDoComprador()` do mock | `/api/demandas`, que o portal já repassa ao serviço de Demanda |
| Nomes das empresas | Constante `EMPRESAS` | Identity (empresa do token) ou o serviço de origem |

Detalhes de cada rota estão na ESP-MRC-001, §7.2 (`docs/mercado/requisitos.md`), e no Swagger em `/docs` do serviço.

## Verificação

```sh
node --test services/mercado-service/integracoes/ux/test/*.test.mjs
```

São 56 casos: os 46 do transporte comum (token, cabeçalhos, erros, timeout, caminhos e bases inseguros, HTTP real em loopback) e 10 das rotas API-04 a API-13. Os testes não comprovam a conexão com o Identity nem com o gateway da AWS.
