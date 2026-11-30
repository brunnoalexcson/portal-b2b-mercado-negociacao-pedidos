import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';

// Dynamic import makes the initial RED explicitly identify the missing module.
let createPedidosHttp;
test.before(async () => {
  ({ createPedidosHttp } = await import('../pedidos-http.mjs'));
});

const path = '/api/v1/pedidos';
const secret = 'real.jwt.signature';
function capture(response = Response.json({ items: [] })) {
  const calls = [];
  const client = createPedidosHttp({
    getToken: () => secret,
    fetchImpl: async (url, options) => {
      calls.push({ url, options });
      return response;
    },
  });
  return { client, calls };
}

test('GET uses the real token, omits cookies and has no body Content-Type', async () => {
  const { client, calls } = capture();
  assert.deepEqual(await client.request('GET', `${path}?size=20`), {
    status: 200, body: { items: [] },
  });
  assert.equal(calls[0].url, '/api/v1/pedidos?size=20');
  assert.equal(calls[0].options.method, 'GET');
  assert.equal(calls[0].options.headers.get('Authorization'), `Bearer ${secret}`);
  assert.equal(calls[0].options.headers.has('Content-Type'), false);
  assert.equal(calls[0].options.body, undefined);
  assert.equal(calls[0].options.credentials, 'omit');
  assert.equal(calls[0].options.redirect, 'error');
});

test('PUT preserves the exact serialized body and idempotency/correlation headers', async () => {
  const { client, calls } = capture();
  const body = '{ "cidade": "São Paulo", "versao": 2 }';
  await client.request('put', `${path}/pedido-1/destino`, {
    headers: { 'Idempotency-Key': 'key-123', 'X-Correlation-ID': 'corr-123' }, body,
  });
  assert.equal(calls[0].options.method, 'PUT');
  assert.equal(calls[0].options.body, body);
  assert.equal(calls[0].options.headers.get('Content-Type'), 'application/json');
  assert.equal(calls[0].options.headers.get('Idempotency-Key'), 'key-123');
  assert.equal(calls[0].options.headers.get('X-Correlation-ID'), 'corr-123');
});

test('object bodies are JSON serialized once', async () => {
  const { client, calls } = capture();
  await client.request('PUT', `${path}/pedido-1/destino`, { body: { versao: 2 } });
  assert.equal(calls[0].options.body, '{"versao":2}');
});

test('case insensitive headers cannot retain mock Authorization or wrong Content-Type', async () => {
  const { client, calls } = capture();
  await client.request('PUT', `${path}/pedido-1/destino`, {
    headers: {
      authorization: 'Bearer demo-BUYER', AUTHORIZATION: 'Bearer another-mock',
      'content-type': 'text/plain', 'x-correlation-id': 'case-123',
    }, body: '{}',
  });
  const headers = calls[0].options.headers;
  assert.equal(headers.get('Authorization'), `Bearer ${secret}`);
  assert.equal(headers.get('Content-Type'), 'application/json');
  assert.equal(headers.get('X-Correlation-ID'), 'case-123');
  assert.equal([...headers.keys()].filter((key) => key === 'authorization').length, 1);
});

test('Headers input is supported and bodyless requests remove Content-Type', async () => {
  const { client, calls } = capture();
  const headers = new Headers({ Authorization: 'Bearer demo', 'Content-Type': 'text/plain' });
  await client.request('GET', path, { headers });
  assert.equal(calls[0].options.headers.get('Authorization'), `Bearer ${secret}`);
  assert.equal(calls[0].options.headers.has('Content-Type'), false);
  assert.equal(headers.get('Authorization'), 'Bearer demo');
});

test('async token provider is consulted for each request without caching', async () => {
  let token = 'first';
  const seen = [];
  const client = createPedidosHttp({ getToken: async () => token, fetchImpl: async (_, options) => {
    seen.push(options.headers.get('Authorization'));
    return Response.json({});
  } });
  await client.request('GET', path);
  token = 'second';
  await client.request('GET', path);
  assert.deepEqual(seen, ['Bearer first', 'Bearer second']);
});

for (const getToken of [undefined, () => null, () => '', async () => '   ']) {
  test(`missing token never falls back to received Authorization (${String(getToken)})`, async () => {
    let sent;
    const client = createPedidosHttp({ getToken, fetchImpl: async (_, options) => {
      sent = options.headers.get('Authorization');
      return Response.json({ codigo: 'TOKEN_INVALIDO' }, { status: 401 });
    } });
    assert.equal((await client.request('GET', path, { headers: { Authorization: 'Bearer demo' } })).status, 401);
    assert.equal(sent, null);
  });
}

for (const status of [401, 403, 409, 422, 500, 503]) {
  test(`preserves HTTP ${status} problem JSON without rewriting fields`, async () => {
    const body = { type: 'about:blank', title: 'API problem', status, codigo: 'API_CODE',
      detail: 'Detail from API', instance: path, correlationId: 'corr-api', timestamp: '2026-11-30T12:00:00Z' };
    const { client } = capture(Response.json(body, { status, headers: { 'Content-Type': 'application/problem+json' } }));
    assert.deepEqual(await client.request('GET', path), { status, body });
  });
}

test('204 has a null body without attempting JSON parsing', async () => {
  const { client } = capture(new Response(null, { status: 204 }));
  assert.deepEqual(await client.request('GET', path), { status: 204, body: null });
});

function assertUnavailable(result, instance = path) {
  assert.equal(result.status, 503);
  assert.equal(result.body.status, 503);
  assert.equal(result.body.type, 'about:blank');
  assert.equal(result.body.codigo, 'DEPENDENCIA_INDISPONIVEL');
  assert.equal(result.body.instance, instance);
  assert.equal(JSON.stringify(result).includes(secret), false);
}

test('network failures return a safe problem and do not expose exception/token', async () => {
  const client = createPedidosHttp({ getToken: () => secret, fetchImpl: async () => { throw new Error(secret); } });
  assertUnavailable(await client.request('GET', path));
});

test('token provider failure returns a safe problem and never sends the request', async () => {
  const client = createPedidosHttp({ getToken: async () => { throw new Error(secret); },
    fetchImpl: async () => { assert.fail('must not call fetch'); } });
  assertUnavailable(await client.request('GET', path));
});

for (const status of [200, 502]) {
  test(`invalid JSON at HTTP ${status} returns a safe dependency problem`, async () => {
    const { client } = capture(new Response(`<html>${secret}</html>`, { status }));
    assertUnavailable(await client.request('GET', path));
  });
}

test('timeout aborts a stalled fetch and returns a dependency problem', async () => {
  let signal;
  const client = createPedidosHttp({ timeoutMs: 15, getToken: () => secret,
    fetchImpl: async (_, options) => { signal = options.signal; return new Promise(() => {}); } });
  assertUnavailable(await client.request('GET', path));
  assert.equal(signal.aborted, true);
});

test('timeout also bounds a stalled response body', async () => {
  const client = createPedidosHttp({ timeoutMs: 15, getToken: () => secret,
    fetchImpl: async () => ({ status: 200, json: () => new Promise(() => {}) }) });
  assertUnavailable(await client.request('GET', path));
});

for (const [baseUrl, want] of [
  ['', '/api/v1/pedidos?size=2'],
  ['/proxy/', '/proxy/api/v1/pedidos?size=2'],
  ['https://pedidos.example/proxy/', 'https://pedidos.example/proxy/api/v1/pedidos?size=2'],
]) {
  test(`configured base ${JSON.stringify(baseUrl)} is used without location globals`, async () => {
    let sent;
    const client = createPedidosHttp({ baseUrl, fetchImpl: async (url) => { sent = url; return Response.json({}); } });
    await client.request('GET', `${path}?size=2`);
    assert.equal(sent, want);
  });
}

for (const invalid of [
  '/api/v1/mercado', '/api/v1/pedidos-externos', '/api/v1/pedidos/../mercado',
  '/api/v1/pedidos/%2e%2e/mercado', '/api/v1/pedidos/%252e%252e/mercado',
  '/api/v1/pedidos/%2f%2fevil.example', '/api/v1/pedidos\\..\\mercado',
  '//evil.example/api/v1/pedidos', 'https://evil.example/api/v1/pedidos',
  'https://pedidos.example/api/v1/pedidos', 'api/v1/pedidos',
  '/api/v1/pedidos#fragment', '/api/v1/pedidos\n',
]) {
  test(`rejects unsafe path ${JSON.stringify(invalid)} before reading token`, async () => {
    let tokens = 0;
    let requests = 0;
    const client = createPedidosHttp({ baseUrl: 'https://pedidos.example', getToken: () => { tokens++; return secret; },
      fetchImpl: async () => { requests++; return Response.json({}); } });
    await assert.rejects(() => client.request('GET', invalid), TypeError);
    assert.equal(tokens, 0);
    assert.equal(requests, 0);
  });
}

for (const baseUrl of [
  '//evil.example', 'javascript:alert(1)', 'https://user:pass@pedidos.example',
  'https://pedidos.example?dest=evil', '/proxy/../other', '/proxy/%2f/other',
]) {
  test(`rejects unsafe base ${JSON.stringify(baseUrl)}`, () => {
    assert.throws(() => createPedidosHttp({ baseUrl }), TypeError);
  });
}

test('native fetch handles real HTTP and never follows a redirect carrying the token', async (t) => {
  const received = [];
  const server = createServer((req, res) => {
    received.push({ url: req.url, auth: req.headers.authorization, cookie: req.headers.cookie });
    if (req.url.endsWith('/redirect')) {
      res.writeHead(302, { Location: '/outside-pedidos' });
      res.end();
    } else {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end('{"items":[]}');
    }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const client = createPedidosHttp({ baseUrl: `http://127.0.0.1:${server.address().port}`, getToken: () => secret });
  assert.deepEqual(await client.request('GET', path), { status: 200, body: { items: [] } });
  assertUnavailable(await client.request('GET', `${path}/redirect`), `${path}/redirect`);
  assert.deepEqual(received, [
    { url: '/api/v1/pedidos', auth: `Bearer ${secret}`, cookie: undefined },
    { url: '/api/v1/pedidos/redirect', auth: `Bearer ${secret}`, cookie: undefined },
  ]);
});
