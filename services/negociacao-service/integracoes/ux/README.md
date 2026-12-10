# Cliente HTTP da Negociação para UX

`negociacao-http.mjs` é o mesmo transporte do `services/pedidos-service/integracoes/ux/pedidos-http.mjs`, restrito às rotas de `/api/v1/negociacoes`. Para usar no portal (`HugoParzival007/portal-b2b-UI-UX`), copie o arquivo para `projeto-final/public/js/` e crie o cliente:

```js
import { createNegociacaoHttp } from './negociacao-http.mjs';

const http = createNegociacaoHttp({
  baseUrl: '', // mesma origem; ou origem/prefixo do gateway, sem /api/v1/negociacoes
  getToken: async () => obterAccessTokenDaSessaoAtual(),
});
const { status, body } = await http.request('GET', '/api/v1/negociacoes?size=20');
```

`obterAccessTokenDaSessaoAtual` é um ponto de integração do portal: o token do Identity depois do `switch-context`. Sem token, a requisição sai sem `Authorization` e a API responde 401. Cookies não são enviados, redirecionamentos são recusados e falha de transporte, token ou timeout (10 s) vira 503 `DEPENDENCIA_INDISPONIVEL`, sem dados fictícios.

| Tela | Rota | Query ou corpo |
|---|---|---|
| Lista | `GET /api/v1/negociacoes` | `page`, `size`, `modo` (`LEILAO_DIRETO` ou `VENDA_DIRETA`), `status` |
| Detalhe | `GET /api/v1/negociacoes/{negociacaoId}` | nenhuma |
| Lances do leilão | `GET /api/v1/negociacoes/{negociacaoId}/lances` | nenhuma |
| Dar lance | `POST /api/v1/negociacoes/{negociacaoId}/lances` | `{"valor": 2600.00, "demandaId": null}` e `Idempotency-Key` |
| Propostas da direta | `GET /api/v1/negociacoes/{negociacaoId}/propostas` | nenhuma |
| Contraproposta | `POST /api/v1/negociacoes/{negociacaoId}/propostas` | `{"precoUnitario": 125.00}` e `Idempotency-Key` |
| Aceitar ou recusar | `POST /api/v1/negociacoes/{negociacaoId}/aceitar` ou `/recusar` | sem corpo; `Idempotency-Key` |

O `Idempotency-Key` tem de 1 a 128 caracteres de `[A-Za-z0-9._-]`; repetir a chave com o mesmo corpo devolve a mesma resposta. Use `acoesPermitidas` do detalhe para mostrar ou esconder os botões. Detalhes de cada rota: ESP-NEG-001, §7.2 (`docs/negociacao/requisitos.md`) e o Swagger em `/docs`.

## Verificação

```sh
node --test services/negociacao-service/integracoes/ux/test/*.test.mjs
```

46 casos do transporte, incluindo HTTP em loopback. Não comprova a conexão com o Identity nem com o gateway da AWS.
