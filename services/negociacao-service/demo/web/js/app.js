// Tela de teste da Negociação. Rotas: #/negociacoes e #/negociacoes/{id}; o perfil pode vir em ?perfil= .

const PERFIS = {
  'comprador-a': { nome: 'Comprador A', escopo: 'BUYER', sigla: 'CA' },
  'comprador-b': { nome: 'Comprador B', escopo: 'BUYER', sigla: 'CB' },
  'fornecedor-x': { nome: 'Fornecedor X', escopo: 'SUPPLIER', sigla: 'FX' },
  'fornecedor-a': { nome: 'Fornecedor A', escopo: 'SUPPLIER', sigla: 'FA' },
};
// a API devolve só IDs; estes nomes são rótulos das empresas fictícias da demo
const EMPRESAS = {
  'e0000000-0000-4000-8000-0000000000a1': 'Comprador A', 'e0000000-0000-4000-8000-0000000000a2': 'Comprador B',
  'e0000000-0000-4000-8000-0000000000b1': 'Fornecedor X', 'e0000000-0000-4000-8000-0000000000b2': 'Fornecedor A',
  'e0000000-0000-4000-8000-0000000000b3': 'Fornecedor B',
};
// demandas da carga da demo (demo/init.sql); na integração viriam do serviço de Demanda
const DEMANDAS = {
  'comprador-a': { id: 'e0000000-0000-4000-8000-0000000000d1', rotulo: 'Milho em grão, 50,00 t' },
  'comprador-b': { id: 'e0000000-0000-4000-8000-0000000000d2', rotulo: 'Milho em grão, 30,00 t' },
};
const MODOS = { LEILAO_DIRETO: 'Leilão', VENDA_DIRETA: 'Venda direta' };
const STATUS = {
  AGUARDANDO_RESERVAS: ['Aguardando reservas', 'warn'], ABERTO: ['Aberta', 'info'], ENCERRADO: ['Venda fechada', 'ok'],
  DESERTO: ['Deserto', 'neutral'], RECUSADO: ['Recusada', 'bad'], EXPIRADO: ['Expirada', 'bad'],
};
const RESERVA = { PENDENTE: ['Pendente', 'warn'], CONFIRMADA: ['Confirmado', 'ok'], RECUSADA: ['Recusado', 'bad'] };
const OFERTA = { PENDENTE: ['Pendente', 'warn'], CONFIRMADA: ['Confirmada', 'ok'], RECUSADA: ['Fora do lote', 'bad'] };

const main = document.getElementById('main-content');
const gaveta = document.getElementById('demo');
const seletor = document.getElementById('perfil');
let perfil = 'comprador-a';
let geracao = 0;      // muda a cada navegação: respostas e temporizadores antigos são ignorados
let temporizadores = [];
let atual = null;     // detalhe aberto
let relogio = 0;      // diferença entre o relógio da API e o do navegador
let recemCriada = null;

// ---------------------------------------------------------------- formatação

const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const brl = (v) => v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
const num = (v, casas = 2) => v.toLocaleString('pt-BR', { minimumFractionDigits: casas, maximumFractionDigits: casas });
// shortcut: a API não devolve a unidade; a demo só usa toneladas.
const qtd = (v) => `${num(v, 0)} t`;
const data = (v) => (v ? new Date(v).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short', timeZone: 'America/Sao_Paulo' }) : '—');
const curto = (id) => `…${String(id).slice(-4)}`;
// produto da carga da demo (demo/init.sql)
const produto = (id) => (id === 'd0000000-0000-4000-8000-000000000002' ? 'Milho em grão' : id);
const empresa = (id) => (id === null ? '—' : id === 'OCULTO' ? 'Oculto' : EMPRESAS[id] || `Empresa ${curto(id)}`);
const centavos = (v) => Math.round(v * 100);
const contagem = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;

function tag([texto, tom]) {
  const icone = { ok: '●', warn: '▲', info: '◆', neutral: '○', bad: '✕' }[tom];
  return `<span class="tag tag-${tom}"><span aria-hidden="true">${icone}</span> ${esc(texto)}</span>`;
}

const situacao = (n) => (n.modo === 'LEILAO_DIRETO' && n.status === 'ABERTO' ? ['Aberto para lances', 'info']
  : n.modo === 'LEILAO_DIRETO' && n.status === 'ENCERRADO' ? ['Encerrado com venda', 'ok'] : STATUS[n.status] || [n.status, 'neutral']);

// só troca o HTML quando muda, para não piscar nem perder o foco a cada atualização
function por(seletorCss, html) {
  const el = main.querySelector(seletorCss);
  if (el && el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
}

function aviso(texto, tipo = 'success') {
  const regiao = document.getElementById(tipo === 'error' ? 'alerts' : 'toasts');
  const div = document.createElement('div');
  div.className = `toast toast-${tipo}`;
  div.innerHTML = `<span class="toast-icon" aria-hidden="true">${tipo === 'error' ? '✕' : '✓'}</span><p>${esc(texto)}</p><button type="button" class="btn-icon" aria-label="Fechar aviso">✕</button>`;
  div.querySelector('button').addEventListener('click', () => div.remove());
  regiao.append(div);
  while (regiao.children.length > 3) regiao.firstElementChild.remove();
  setTimeout(() => div.remove(), 6000);
}

function confirmar(titulo, texto, rotulo) {
  return new Promise((resolve) => {
    const d = document.createElement('dialog');
    d.className = 'dialog';
    d.innerHTML = `<div class="dialog-head"><h2>${esc(titulo)}</h2></div><div class="dialog-body"><p>${esc(texto)}</p>
      <div class="row-actions"><button type="button" class="btn btn-primary" data-sim>${esc(rotulo)}</button>
      <button type="button" class="btn btn-secondary" data-nao>Voltar</button></div></div>`;
    const fechar = (resposta) => { d.close(); d.remove(); resolve(resposta); };
    d.querySelector('[data-sim]').addEventListener('click', () => fechar(true));
    d.querySelector('[data-nao]').addEventListener('click', () => fechar(false));
    d.addEventListener('cancel', () => fechar(false));
    document.body.append(d);
    d.showModal();
  });
}

// ---------------------------------------------------------------- API

async function api(metodo, caminho, corpo) {
  const cabecalhos = { 'X-Perfil': perfil };
  if (metodo === 'POST') cabecalhos['Idempotency-Key'] = crypto.randomUUID();
  if (corpo) cabecalhos['Content-Type'] = 'application/json';
  try {
    const r = await fetch(caminho, { method: metodo, headers: cabecalhos, body: corpo && JSON.stringify(corpo) });
    return { status: r.status, body: await r.json().catch(() => ({})) };
  } catch {
    return { status: 0, body: { title: 'Sem conexão', detail: 'Não foi possível falar com a demonstração.' } };
  }
}

const mensagemDeErro = (body) => [body.title, typeof body.detail === 'string' ? body.detail : ''].filter(Boolean).join(': ') || 'Erro inesperado';

async function agir(botao, caminho, corpo, sucesso) {
  botao.disabled = true;
  const r = await api('POST', caminho, corpo);
  if (r.status >= 200 && r.status < 300) aviso(sucesso);
  else aviso(`${mensagemDeErro(r.body)}${r.body.codigo ? ` (${r.body.codigo})` : ''}`, 'error');
  botao.disabled = false;
  await atualizar?.();
  return r.status < 300;
}

// ---------------------------------------------------------------- lista

let atualizar = null;
const filtros = { modo: '', status: '', page: 1 };

function lista() {
  const g = geracao;
  main.innerHTML = `
    <div class="page-head"><div><h1>Negociações</h1>
      <p class="lead">Leilões abertos a todos os compradores e fornecedores, e as vendas diretas da sua empresa.</p></div></div>
    <section class="card" aria-labelledby="lista-t">
      <h2 id="lista-t" class="sr-only">Lista de negociações</h2>
      <form class="filters" role="search" aria-label="Filtros">
        <div class="field"><label for="f-modo">Modo</label><select id="f-modo"><option value="">Todos</option>${Object.entries(MODOS).map(([v, t]) => `<option value="${v}">${t}</option>`).join('')}</select></div>
        <div class="field"><label for="f-status">Situação</label><select id="f-status"><option value="">Todas</option>${Object.entries(STATUS).map(([v, [t]]) => `<option value="${v}">${t}</option>`).join('')}</select></div>
      </form>
      <div id="tabela"><p class="state state-loading"><span class="spinner" aria-hidden="true"></span> Carregando negociações…</p></div>
      <div id="paginas"></div>
    </section>`;
  const f = main.querySelector('form');
  f.querySelector('#f-modo').value = filtros.modo;
  f.querySelector('#f-status').value = filtros.status;
  f.addEventListener('change', () => {
    filtros.modo = f.querySelector('#f-modo').value;
    filtros.status = f.querySelector('#f-status').value;
    filtros.page = 1;
    atualizar();
  });
  main.querySelector('#paginas').addEventListener('click', (e) => {
    if (e.target.dataset.passo) { filtros.page += Number(e.target.dataset.passo); atualizar(); }
  });

  atualizar = async () => {
    const q = new URLSearchParams({ page: filtros.page, size: 10 });
    if (filtros.modo) q.set('modo', filtros.modo);
    if (filtros.status) q.set('status', filtros.status);
    const r = await api('GET', `/api/v1/negociacoes?${q}`);
    if (g !== geracao) return;
    if (r.status !== 200) { por('#tabela', `<div class="state state-error">${esc(mensagemDeErro(r.body))}</div>`); return; }
    const { items, total, page } = r.body;
    const paginas = Math.max(1, Math.ceil(total / 10));
    por('#tabela', items.length === 0
      ? '<div class="state state-empty"><p>Nenhuma negociação para este perfil. Crie uma em <strong>Controles do demo</strong>.</p></div>'
      : `<div class="table-scroll" tabindex="0"><table><caption class="sr-only">Negociações</caption>
        <thead><tr><th scope="col">Negociação</th><th scope="col">Modo</th><th scope="col">Situação</th><th scope="col">Produto</th><th scope="col">Prazo</th><th scope="col">Criada em</th></tr></thead>
        <tbody>${items.map((n) => `<tr><th scope="row"><a class="clickable-id" href="#/negociacoes/${esc(n.negociacaoId)}">${MODOS[n.modo]} ${esc(curto(n.negociacaoId))}</a></th>
          <td>${MODOS[n.modo]}</td><td>${tag(situacao(n))}</td><td>${esc(produto(n.produtoId))}</td>
          <td>${data(n.dataFim || n.expiraEm)}</td><td>${data(n.criadoEm)}</td></tr>`).join('')}</tbody></table></div>`);
    por('#paginas', paginas > 1 ? `<div class="pager"><button type="button" class="btn btn-secondary btn-sm" data-passo="-1" ${page > 1 ? '' : 'disabled'}>Anterior</button>
      <span>Página ${page} de ${paginas}</span><button type="button" class="btn btn-secondary btn-sm" data-passo="1" ${page < paginas ? '' : 'disabled'}>Próxima</button></div>` : '');
  };
}

// ---------------------------------------------------------------- detalhe

function cabecalho(n, lead) {
  por('#titulo', `${MODOS[n.modo]} ${esc(curto(n.negociacaoId))} <span class="status-pill">${tag(situacao(n))}</span>`);
  por('#lead', lead);
}

function etapas(passos) {
  por('#etapas', passos.map(([estado, titulo, texto], i) => `<li class="${estado}" ${estado === 'is-current' ? 'aria-current="step"' : ''}>
    <span class="step-num" aria-hidden="true">${estado === 'is-done' ? '✓' : i + 1}</span><span>${esc(titulo)}<small>${esc(texto)}</small></span></li>`).join(''));
}

function prazo() {
  const el = main.querySelector('#prazo');
  if (!el || !atual) return;
  const fim = atual.dataFim || atual.expiraEm;
  if (atual.status !== 'ABERTO' && atual.status !== 'AGUARDANDO_RESERVAS') {
    por('#prazo', `<p class="small muted">Encerrada em</p><p><strong>${data(atual.encerradoEm)}</strong></p>`);
    return;
  }
  const s = Math.max(0, Math.floor((Date.parse(fim) - Date.now() - relogio) / 1000));
  const [h, m] = [Math.floor(s / 3600), Math.floor((s % 3600) / 60)];
  por('#prazo', `<p class="small">${atual.modo === 'LEILAO_DIRETO' ? 'Encerra em' : 'Responder em até'}</p>
    <p class="deadline-value" role="timer">${String(h).padStart(2, '0')}h ${String(m).padStart(2, '0')}min ${String(s % 60).padStart(2, '0')}s</p>
    <p class="small muted">Prazo: ${data(fim)}</p>`);
}

function resumo(linhas) {
  return `<dl class="summary">${linhas.filter(Boolean).map(([t, v]) => `<div><dt>${esc(t)}</dt><dd>${v}</dd></div>`).join('')}</dl>`;
}

function lerValor(campo) {
  const texto = campo.value.trim();
  const v = Number(texto.includes(',') ? texto.replace(/\./g, '').replace(',', '.') : texto);
  const invalido = !texto || !Number.isFinite(v) || v <= 0;
  campo.setAttribute('aria-invalid', invalido);
  if (invalido) { aviso('Informe um valor em reais, por exemplo 125,00.', 'error'); campo.focus(); return null; }
  return v;
}

function moldeDireta(n) {
  main.innerHTML = `
    <div class="page-head"><div><h1 id="titulo"></h1><p class="lead" id="lead"></p></div><div class="deadline card" id="prazo"></div></div>
    <ol class="stepper card" id="etapas" aria-label="Etapas da negociação"></ol>
    <div class="grid-main-aside">
      <section class="card" aria-labelledby="prop-t"><div class="card-head"><h2 id="prop-t">Propostas</h2></div><div id="propostas"></div></section>
      <aside class="stack">
        <section class="card" aria-labelledby="res-t"><div class="card-head"><h2 id="res-t">Resumo</h2></div><div id="resumo"></div>
          <form id="acoes" novalidate>
            <div class="field bid-form"><label for="preco">Sua contraproposta (R$ por tonelada)</label><input id="preco" inputmode="decimal" autocomplete="off" placeholder="125,00"></div>
            <div class="action-stack">
              <button type="button" class="btn btn-primary" id="aceitar">Aceitar preço atual</button>
              <button type="submit" class="btn btn-secondary" id="propor">Enviar contraproposta</button>
              <button type="button" class="btn btn-ghost" id="recusar">Recusar negociação</button>
            </div>
            <p class="reason" id="motivo" aria-live="polite"></p>
          </form>
        </section>
      </aside>
    </div>`;
  const base = `/api/v1/negociacoes/${n.negociacaoId}`;
  main.querySelector('#acoes').addEventListener('submit', async (e) => {
    e.preventDefault();
    const campo = main.querySelector('#preco');
    const precoUnitario = lerValor(campo);
    if (precoUnitario !== null && await agir(e.submitter, `${base}/propostas`, { precoUnitario }, 'Contraproposta enviada.')) campo.value = '';
  });
  main.querySelector('#aceitar').addEventListener('click', async (e) => {
    const botao = e.currentTarget;
    const texto = `Fechar ${qtd(atual.quantidade)} a ${brl(atual.precoAtual)} por tonelada, total de ${brl(atual.quantidade * atual.precoAtual)}. Não é possível desfazer.`;
    if (await confirmar('Aceitar o preço?', texto, 'Aceitar e fechar')) agir(botao, `${base}/aceitar`, null, 'Negociação fechada.');
  });
  main.querySelector('#recusar').addEventListener('click', async (e) => {
    const botao = e.currentTarget;
    if (await confirmar('Recusar a negociação?', 'Ela é encerrada sem venda. Não é possível desfazer.', 'Recusar')) agir(botao, `${base}/recusar`, null, 'Negociação recusada.');
  });
}

function pintarDireta(n, propostas) {
  const aberta = n.status === 'ABERTO';
  const lado = PERFIS[perfil].escopo;
  const outro = lado === 'BUYER' ? `Fornecedor: ${empresa(n.fornecedorId)}` : `Comprador: ${empresa(n.compradorId)}`;
  cabecalho(n, `${esc(produto(n.produtoId))} · ${qtd(n.quantidade)} · ${esc(outro)}${n.compraImediata ? ' · Compra imediata' : ''}`);
  const fim = n.status === 'ENCERRADO' ? ['is-done', 'Venda fechada', data(n.encerradoEm)]
    : aberta ? ['', 'Fechamento', 'Aguardando acordo'] : ['is-na', 'Sem venda', STATUS[n.status][0]];
  etapas([
    ['is-done', 'Negociação aberta', data(n.criadoEm)],
    n.compraImediata
      ? [n.reservaSituacao === 'PENDENTE' && aberta ? 'is-current' : 'is-done', 'Reserva de estoque', RESERVA[n.reservaSituacao][0]]
      : [aberta ? 'is-current' : 'is-done', 'Propostas', contagem(n.totalPropostas, 'proposta', 'propostas')],
    fim,
  ]);
  por('#propostas', `<ul class="proposals">${propostas.map((p, i) => {
    const vale = i === propostas.length - 1;
    const marca = vale && n.status === 'ENCERRADO' ? tag(['Preço fechado', 'ok']) : vale && aberta ? tag(['Preço atual', 'info']) : '';
    return `<li><article class="proposal ${vale && (aberta || n.status === 'ENCERRADO') ? 'is-selected' : ''}">
      <div class="proposal-head"><strong>${p.autor === lado ? 'Você' : p.autor === 'BUYER' ? 'Comprador' : 'Fornecedor'}</strong>
        <span class="muted small">Proposta ${p.sequencia}${p.sequencia === 1 ? ' · preço anunciado' : ''}</span> ${marca}</div>
      <dl class="proposal-data"><div><dt>Preço por tonelada</dt><dd>${brl(p.precoUnitario)}</dd></div>
        <div><dt>Total (${qtd(n.quantidade)})</dt><dd>${brl(p.precoUnitario * n.quantidade)}</dd></div>
        <div><dt>Enviada em</dt><dd>${data(p.criadoEm)}</dd></div></dl></article></li>`;
  }).join('')}</ul>`);
  por('#resumo', resumo([
    ['Preço anunciado', `${brl(n.precoOferta)} / t`],
    ['Preço atual', `${brl(n.precoAtual)} / t`],
    ['Total atual', brl(n.quantidade * n.precoAtual)],
    aberta && !n.compraImediata && ['Vez de', n.vez === lado ? '<strong>Você</strong>' : n.vez === 'BUYER' ? 'Comprador' : 'Fornecedor'],
    ['Estoque', tag(RESERVA[n.reservaSituacao])],
  ]) + (n.status === 'ENCERRADO' ? '<div class="action-stack"><button type="button" class="btn btn-secondary" data-pedidos>Pedidos desta negociação</button></div>' : ''));

  const pode = (acao) => n.acoesPermitidas.includes(acao);
  main.querySelector('#acoes').hidden = !aberta || n.compraImediata;
  main.querySelector('#preco').disabled = !pode('PROPOR');
  main.querySelector('#propor').disabled = !pode('PROPOR');
  main.querySelector('#aceitar').disabled = !pode('ACEITAR');
  main.querySelector('#recusar').disabled = !pode('RECUSAR');
  let motivo = '';
  if (!pode('PROPOR')) motivo = 'Aguardando a resposta da outra parte. Você ainda pode recusar.';
  else if (!pode('ACEITAR')) motivo = 'Aceitar fica disponível quando o estoque for reservado.';
  por('#motivo', aberta && !n.compraImediata ? motivo : '');
  if (n.compraImediata && aberta) por('#resumo', `${main.querySelector('#resumo').innerHTML}<p class="note">Compra imediata pelo preço anunciado: fecha sozinha quando o estoque for reservado.</p>`);
}

function moldeLeilao(n) {
  main.innerHTML = `
    <div class="page-head"><div><h1 id="titulo"></h1><p class="lead" id="lead"></p></div><div class="deadline card" id="prazo"></div></div>
    <ol class="stepper card" id="etapas" aria-label="Etapas do leilão"></ol>
    <div class="grid-main-aside">
      <div class="stack">
        <section class="card" aria-labelledby="lan-t"><div class="card-head"><h2 id="lan-t">Lances</h2></div><div id="lances"></div></section>
        <section class="card" aria-labelledby="of-t"><div class="card-head"><h2 id="of-t">Ofertas do lote</h2></div><div id="ofertas"></div></section>
      </div>
      <aside class="stack">
        <section class="card" aria-labelledby="res-t"><div class="card-head"><h2 id="res-t">Resumo do lote</h2></div><div id="resumo"></div>
          <form id="acoes" novalidate>
            <div class="field bid-form"><label for="demanda">Demanda atendida</label><select id="demanda"></select>
              <p class="hint">Se você vencer, a quantidade é abatida desta demanda.</p></div>
            <div class="field"><label for="valor">Seu lance (valor total pelo lote)</label><input id="valor" inputmode="decimal" autocomplete="off">
              <p class="hint" id="dica"></p></div>
            <div class="action-stack"><button type="submit" class="btn btn-primary" id="lancar">Dar lance</button></div>
          </form>
          <p class="reason" id="motivo" aria-live="polite"></p>
        </section>
      </aside>
    </div>`;
  main.querySelector('#acoes').addEventListener('submit', async (e) => {
    e.preventDefault();
    const botao = e.submitter;
    const campo = main.querySelector('#valor');
    const valor = lerValor(campo);
    if (valor === null) return;
    const demandaId = main.querySelector('#demanda').value;
    const texto = `Você oferece ${brl(valor)} pelo lote inteiro de ${qtd(atual.quantidadeTotal)}. ${demandaId ? 'Se vencer, a quantidade é abatida da sua demanda.' : 'Nenhuma demanda será abatida.'} O lance não pode ser retirado.`;
    if (await confirmar('Confirmar lance?', texto, 'Dar lance')
      && await agir(botao, `/api/v1/negociacoes/${n.negociacaoId}/lances`, demandaId ? { valor, demandaId } : { valor }, 'Lance registrado.')) campo.value = '';
  });
}

function pintarLeilao(n, lances) {
  const aberto = n.status === 'ABERTO';
  const esperando = n.status === 'AGUARDANDO_RESERVAS';
  const noLote = n.ofertas.filter((o) => o.situacao !== 'RECUSADA').length;
  // com todas as reservas recusadas não há lote, e os lances nunca abriram
  const semLote = noLote === 0;
  cabecalho(n, `${esc(produto(n.produtoId))} · ${semLote ? 'nenhuma oferta reservada' : `lote de ${qtd(n.quantidadeTotal)} · ${contagem(noLote, 'oferta', 'ofertas')}`}`);
  etapas([
    [esperando ? 'is-current' : semLote ? 'is-na' : 'is-done', 'Reserva das ofertas', esperando ? 'Aguardando o estoque' : semLote ? 'Todas recusadas' : 'Concluída'],
    [aberto ? 'is-current' : esperando ? '' : semLote ? 'is-na' : 'is-done', 'Lances', semLote ? 'Não abriram' : contagem(n.totalLances, 'lance', 'lances')],
    n.status === 'ENCERRADO' ? ['is-done', 'Vencedor definido', empresa(n.compradorId)]
      : n.status === 'DESERTO' ? ['is-na', 'Sem venda', 'Leilão deserto'] : ['', 'Encerramento', data(n.dataFim)],
  ]);
  const melhor = n.melhorLance;
  const souEu = (id) => EMPRESAS[id] === PERFIS[perfil].nome && PERFIS[perfil].escopo === 'BUYER';
  const minimo = (melhor ? centavos(melhor.valor) + centavos(n.incrementoMinimo) : centavos(n.precoInicial)) / 100;
  por('#lances', lances.length === 0
    ? `<div class="state state-empty"><p>${esperando ? 'Os lances abrem quando o estoque das ofertas for reservado.'
      : aberto ? `Nenhum lance ainda. O primeiro precisa ser de pelo menos <strong>${brl(n.precoInicial)}</strong>.`
        : semLote ? 'Os lances não abriram: nenhuma oferta teve o estoque reservado.' : 'O leilão terminou sem lances.'}</p></div>`
    : `<div class="table-scroll" tabindex="0"><table><caption class="sr-only">Lances do leilão, do mais recente ao mais antigo</caption>
      <thead><tr><th scope="col">Lance</th><th scope="col">Comprador</th><th scope="col" class="num">Valor do lote</th><th scope="col">Quando</th></tr></thead>
      <tbody>${[...lances].reverse().map((l) => {
        const eMelhor = melhor && l.lanceId === melhor.lanceId;
        return `<tr class="${eMelhor ? 'is-selected' : ''}"><th scope="row">${l.sequencia}</th>
          <td>${souEu(l.compradorId) ? '<strong>Você</strong>' : esc(l.compradorId === 'OCULTO' ? 'Outro comprador (oculto)' : empresa(l.compradorId))}
            ${eMelhor ? tag([n.status === 'ENCERRADO' ? 'Vencedor' : 'Melhor lance', 'ok']) : ''}</td>
          <td class="num">${brl(l.valor)}</td><td>${data(l.criadoEm)}</td></tr>`;
      }).join('')}</tbody></table></div>`);
  por('#ofertas', `<div class="table-scroll" tabindex="0"><table><caption class="sr-only">Ofertas que formam o lote</caption>
    <thead><tr><th scope="col">Fornecedor</th><th scope="col" class="num">Quantidade</th><th scope="col" class="num">Valor no lote</th><th scope="col">Reserva</th></tr></thead>
    <tbody>${n.ofertas.map((o) => `<tr><th scope="row" class="nowrap">${esc(empresa(o.fornecedorId))}</th>
      <td class="num">${qtd(o.quantidade)}<br><span class="muted small">${brl(o.precoUnitario)} / t</span></td>
      <td class="num">${brl(o.valorItem)}<br><span class="muted small">${o.situacao === 'RECUSADA' ? '—' : `${num(o.participacao * 100)}% do lote`}</span></td>
      <td>${tag(OFERTA[o.situacao])}</td></tr>`).join('')}</tbody></table></div>`);
  por('#resumo', resumo([
    ['Preço inicial', brl(n.precoInicial)],
    ['Incremento mínimo', brl(n.incrementoMinimo)],
    ['Melhor lance', melhor ? brl(melhor.valor) : '—'],
    aberto && ['Próximo lance mínimo', brl(minimo)],
    n.status === 'ENCERRADO' && ['Vencedor', esc(souEu(n.compradorId) ? 'Você' : empresa(n.compradorId))],
  ]) + (aberto && PERFIS[perfil].escopo === 'BUYER' ? '<p class="note">Os outros compradores aparecem como ocultos. Os valores são sempre visíveis.</p>' : '')
    // só o vencedor e os fornecedores do lote têm pedidos neste leilão
    + (n.status === 'ENCERRADO' && (souEu(n.compradorId) || n.ofertas.some((o) => o.situacao === 'CONFIRMADA' && EMPRESAS[o.fornecedorId] === PERFIS[perfil].nome))
      ? '<div class="action-stack"><button type="button" class="btn btn-secondary" data-pedidos>Pedidos desta negociação</button></div>' : ''));

  const pode = n.acoesPermitidas.includes('DAR_LANCE');
  main.querySelector('#acoes').hidden = !pode;
  const demanda = DEMANDAS[perfil];
  por('#demanda', demanda ? `<option value="${demanda.id}">${demanda.rotulo}</option><option value="">Nenhuma demanda</option>` : '');
  por('#dica', `Mínimo agora: ${brl(minimo)}`);
  main.querySelector('#valor').placeholder = num(minimo);
  let motivo = '';
  if (esperando) motivo = 'Os lances são liberados quando todas as ofertas responderem a reserva.';
  else if (aberto && !pode) motivo = PERFIS[perfil].escopo === 'SUPPLIER' ? 'Só compradores dão lance.' : 'Este perfil não pode dar lance neste leilão.';
  por('#motivo', motivo);
}

function detalhe(id) {
  const g = geracao;
  let modo = null;
  main.innerHTML = '<p class="state state-loading"><span class="spinner" aria-hidden="true"></span> Carregando negociação…</p>';
  atualizar = async () => {
    const r = await api('GET', `/api/v1/negociacoes/${encodeURIComponent(id)}`);
    if (g !== geracao) return;
    if (r.status !== 200) {
      if (r.status === 404 && recemCriada === id) return; // o serviço ainda está consumindo o evento
      atual = null;
      modo = null;
      main.innerHTML = `<div class="page-head"><div><h1>Negociação indisponível</h1><p class="lead">${esc(r.status === 404
        ? 'Ela não existe ou este perfil não participa dela. Vendas diretas só aparecem para o comprador e o fornecedor envolvidos.'
        : mensagemDeErro(r.body))}</p></div><div class="head-actions"><a class="btn btn-secondary" href="#/negociacoes">Voltar à lista</a></div></div>`;
      return;
    }
    const n = r.body;
    const direta = n.modo === 'VENDA_DIRETA';
    const filhos = await api('GET', `/api/v1/negociacoes/${encodeURIComponent(id)}/${direta ? 'propostas' : 'lances'}?size=100`);
    if (g !== geracao) return;
    recemCriada = null;
    atual = n;
    relogio = Date.parse(n.agora) - Date.now();
    if (modo !== n.modo) { modo = n.modo; (direta ? moldeDireta : moldeLeilao)(n); }
    // shortcut: uma página de até 100 propostas ou lances; paginar se a demo passar disso.
    (direta ? pintarDireta : pintarLeilao)(n, filhos.body.items || []);
    prazo();
    reservasDaGaveta();
  };
}

main.addEventListener('click', (e) => {
  if (e.target.closest('[data-pedidos]')) aviso(`Na integração, abre /pedidos?negociacaoId=${atual.negociacaoId}. A tela de Pedidos é de outro grupo.`);
});

// ---------------------------------------------------------------- controles do demo

function reservasDaGaveta() {
  const el = document.getElementById('demo-reservas');
  const pendentes = !atual ? [] : atual.modo === 'VENDA_DIRETA'
    ? (atual.status === 'ABERTO' && atual.reservaSituacao === 'PENDENTE' ? [[null, 'Estoque da venda direta']] : [])
    : atual.ofertas.filter((o) => o.situacao === 'PENDENTE' && atual.status === 'AGUARDANDO_RESERVAS')
      .map((o) => [o.fornecimentoId, `Oferta do ${empresa(o.fornecedorId)}`]);
  const html = pendentes.length === 0 ? `<p class="muted">${atual ? 'Nenhuma reserva pendente nesta negociação.' : 'Abra uma negociação para responder a reserva.'}</p>`
    : pendentes.map(([oferta, rotulo]) => `<p><strong>${esc(rotulo)}</strong></p><div class="row-actions">
        <button type="button" class="btn btn-secondary btn-sm" data-reserva="CONFIRMADA" data-oferta="${esc(oferta ?? '')}">Confirmar</button>
        <button type="button" class="btn btn-secondary btn-sm" data-reserva="RECUSADA" data-oferta="${esc(oferta ?? '')}">Recusar</button></div>`).join('');
  if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
}

async function demo(caminho, corpo) {
  const r = await fetch(caminho, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: corpo && JSON.stringify(corpo) })
    .catch(() => null);
  if (r?.ok) return r.json();
  aviso('O demo não respondeu. Veja se a demonstração está no ar.', 'error');
  return null;
}

gaveta.addEventListener('click', async (e) => {
  const botao = e.target.closest('button');
  if (e.target === gaveta || botao?.id === 'demo-close') { gaveta.close(); return; }
  if (!botao) return;
  if (botao.dataset.cenario) {
    const tipo = botao.dataset.cenario;
    botao.disabled = true;
    const r = await demo(`/demo/cenarios/${tipo}`);
    botao.disabled = false;
    if (!r) return;
    gaveta.close();
    // a venda direta só é visível para os participantes; o leilão, o Fornecedor X não acompanha
    const participa = tipo.startsWith('leilao') ? perfil !== 'fornecedor-x' : ['comprador-a', 'fornecedor-x'].includes(perfil);
    if (!participa) trocarPerfil('comprador-a');
    recemCriada = r.negociacaoId;
    location.hash = `#/negociacoes/${r.negociacaoId}`;
    aviso('O Mercado publicou a negociação.');
  } else if (botao.dataset.reserva && atual) {
    botao.disabled = true;
    const corpo = { negociacaoId: atual.negociacaoId, situacao: botao.dataset.reserva, fornecimentoId: botao.dataset.oferta || null };
    if (await demo('/demo/reservas', corpo)) aviso(`O Pedidos respondeu: reserva ${botao.dataset.reserva.toLowerCase()}.`);
    botao.disabled = false;
  }
});
document.getElementById('btn-demo').addEventListener('click', () => { reservasDaGaveta(); gaveta.showModal(); });

// ---------------------------------------------------------------- navegação

function trocarPerfil(novo) {
  perfil = PERFIS[novo] ? novo : 'comprador-a';
  localStorage.setItem('perfil', perfil);
  seletor.value = perfil;
  const p = PERFIS[perfil];
  document.getElementById('avatar').textContent = p.sigla;
  document.getElementById('user-name').textContent = p.nome;
  document.getElementById('user-role').textContent = p.escopo === 'BUYER' ? 'Comprador (perfil demo)' : 'Fornecedor (perfil demo)';
}

function navegar() {
  const [caminho, consulta] = location.hash.slice(1).split('?');
  const pedido = new URLSearchParams(consulta).get('perfil');
  if (pedido) trocarPerfil(pedido);
  geracao += 1;
  temporizadores.forEach(clearInterval);
  atual = null;
  reservasDaGaveta();
  const id = caminho.match(/^\/negociacoes\/(.+)$/)?.[1];
  if (id) detalhe(id); else lista();
  atualizar();
  temporizadores = [setInterval(() => atualizar(), 2000), setInterval(prazo, 1000)];
  document.body.classList.remove('nav-open');
}

seletor.addEventListener('change', () => {
  trocarPerfil(seletor.value);
  history.replaceState(null, '', location.hash.split('?')[0]);
  navegar();
});
const menu = (aberto) => {
  document.body.classList.toggle('nav-open', aberto);
  document.getElementById('menu-toggle').setAttribute('aria-expanded', aberto);
};
document.getElementById('menu-toggle').addEventListener('click', () => menu(true));
document.getElementById('nav-close').addEventListener('click', () => menu(false));
document.getElementById('nav-overlay').addEventListener('click', () => menu(false));
window.addEventListener('hashchange', navegar);
trocarPerfil(localStorage.getItem('perfil'));
navegar();
