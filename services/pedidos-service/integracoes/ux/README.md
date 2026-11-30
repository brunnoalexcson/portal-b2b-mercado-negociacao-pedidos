# Cliente HTTP de Pedidos para UX

Patch preparado contra `HugoParzival007/portal-b2b-UI-UX`, main `ab173f7a0dbd245fe275f4108d21ff2efdb1b961` (30/11/2026). A aplicação neste repositório entrega o adaptador; UX precisa aplicar e publicar sua interface.

Na raiz de um checkout limpo dessa revisão de UX:

```sh
git apply --check /caminho/projeto-final.patch
git apply /caminho/projeto-final.patch
cd projeto-final
node --test 'test/*.test.mjs'
```

O patch inclui `public/js/pedidos-http.mjs`, configuração opcional em `pages.js`, nome do produto na lista, projeção equivalente no mock, resumo de frete separado e MIME de módulos no servidor de teste. O patch mantém os demais setores no mock existente.

Antes de carregar o módulo principal da página, o integrador deve definir:

```js
globalThis.portalPedidosConfig = {
  mode: 'api',
  baseUrl: '', // mesma origem; ou origem/prefixo do gateway, sem /api/v1/pedidos
  getToken: async () => obterAccessTokenDaSessaoAtual(),
};
```

`obterAccessTokenDaSessaoAtual` é um ponto de integração, não uma função já fornecida por este projeto. Implementá-la com a sessão do Identity e contexto atual. A escolha de perfil na demo não autentica o usuário; a autorização é sempre feita pela API. Nunca usar o emissor de teste local ou `demo-*` em produção. Sem configuração, o modo anterior de demonstração permanece explícito; em modo API, falha de conexão nunca retorna dados fictícios.

`baseUrl` aceita origem HTTP(S), origem com prefixo, prefixo relativo à raiz ou vazio. Somente rotas de `/api/v1/pedidos` são aceitas; redirecionamentos são recusados. Em produção usar HTTPS confiável. Para origens diferentes, configurar CORS no gateway/backend antes da homologação; preferir proxy de mesma origem. A Vercel pública não foi alterada por este patch.

A interface continua recebendo `{status, body}`. O cliente preserva respostas de erro HTTP, a chave de idempotência e JSON já serializado; falhas de transporte/token/timeout/JSON retornam indisponibilidade 503. O token é consultado em cada requisição e substitui qualquer Authorization do mock. Cookies não são enviados. Tempo limite padrão: 10 segundos.

## Verificação

```sh
node --test services/pedidos-service/integracoes/ux/test/*.test.mjs
```

46 casos do transporte, incluindo HTTP em loopback. A base UX com o patch passa seus 65 testes. Isso não comprova conexão com Identity, gateway ou banco na AWS. A homologação exige JWT contextualizado real, JWKS acessível, decisão Banco/Infra sobre legado, duas réplicas prontas e teste dos parceiros.

O histórico da interface dessa base ainda carrega apenas as primeiras 100 versões; a API oferece paginação. Esse limite deve ser removido por UX antes de afirmar cobertura completa de históricos extensos.
