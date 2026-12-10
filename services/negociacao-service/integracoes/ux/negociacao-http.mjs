/**
 * HTTP transport for the Negociação UX (browser or Node >= 22, no dependencies).
 * baseUrl is an origin, an origin + proxy prefix, a root-relative proxy prefix,
 * or empty for same-origin. It must not include /api/v1/negociacoes itself.
 * getToken returns the current raw access token (sync/async), never a demo token.
 * Missing tokens are sent unauthenticated so the API can return its own 401.
 * Request paths must be root-relative /api/v1/negociacoes paths; absolute URLs,
 * encoded path segments and traversal are rejected before consulting getToken.
 */
export function createNegociacaoHttp({
  baseUrl = '', getToken, fetchImpl = globalThis.fetch, timeoutMs = 10_000,
} = {}) {
  const base = normalizeBase(baseUrl);
  if (typeof fetchImpl !== 'function' || (getToken !== undefined && typeof getToken !== 'function')) {
    throw new TypeError('Provedor HTTP ou de autenticação inválido.');
  }
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new TypeError('O timeout deve ser um número positivo de milissegundos.');
  }

  return {
    async request(method, path, { headers = {}, body } = {}) {
      // Validate outside the transport catch: invalid destinations are caller errors.
      if (typeof path !== 'string' || /[\s\\#]/u.test(path)
        || !/^\/api\/v1\/negociacoes(?:\/[A-Za-z0-9_-]+)*\/?$/.test(path.split('?')[0])) {
        throw new TypeError('Caminho fora da API de Negociação.');
      }
      const instance = path.split('?')[0];
      const controller = new AbortController();
      let timer;
      try {
        const timeout = new Promise((_, reject) => {
          timer = setTimeout(() => {
            controller.abort();
            reject(new Error('Timeout de Negociação.'));
          }, timeoutMs);
        });
        const operation = (async () => {
          const outgoing = new Headers(headers);
          outgoing.delete('Authorization');
          outgoing.delete('Content-Type');
          if (!outgoing.has('Accept')) outgoing.set('Accept', 'application/json');
          if (body !== undefined) outgoing.set('Content-Type', 'application/json');

          const token = getToken ? await getToken() : undefined;
          controller.signal.throwIfAborted();
          if (typeof token === 'string' && token.trim()) {
            outgoing.set('Authorization', `Bearer ${token.trim()}`);
          }
          const response = await fetchImpl(`${base}${path}`, {
            method: String(method).toUpperCase(),
            headers: outgoing,
            body: body === undefined || typeof body === 'string' ? body : JSON.stringify(body),
            credentials: 'omit',
            // Redirects could escape the allowed origin/path while carrying auth.
            redirect: 'error',
            signal: controller.signal,
          });
          return { status: response.status, body: response.status === 204 ? null : await response.json() };
        })();
        return await Promise.race([operation, timeout]);
      } catch {
        // Never expose transport/provider exceptions: they may contain credentials.
        return {
          status: 503,
          body: {
            type: 'about:blank', title: 'Serviço indisponível', status: 503,
            codigo: 'DEPENDENCIA_INDISPONIVEL',
            detail: 'Não foi possível acessar o serviço de Negociação.',
            instance, correlationId: null, timestamp: new Date().toISOString(),
          },
        };
      } finally {
        clearTimeout(timer);
      }
    },
  };
}

function normalizeBase(baseUrl) {
  const invalid = () => { throw new TypeError('Base HTTP de Negociação inválida.'); };
  if (typeof baseUrl !== 'string' || /[\s\\?#]/u.test(baseUrl)) return invalid();
  if (!baseUrl) return '';
  let origin = '';
  let prefix = baseUrl;
  if (!baseUrl.startsWith('/')) {
    const match = /^https?:\/\/[^/]+(\/.*)?$/i.exec(baseUrl);
    if (!match) return invalid();
    let parsed;
    try { parsed = new URL(baseUrl); } catch { return invalid(); }
    if (parsed.username || parsed.password) return invalid();
    origin = parsed.origin;
    prefix = match[1] || '';
  }
  if (prefix && (!/^\/(?:[A-Za-z0-9_~.-]+\/?)*$/.test(prefix)
    || prefix.split('/').some((segment) => segment === '.' || segment === '..'))) {
    return invalid();
  }
  return origin + prefix.replace(/\/$/, '');
}
