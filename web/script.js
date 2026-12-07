/* ============================================================================
   FeedbackAÍ — script.js
   Liga o front à API (src/api/main.py) e cuida de todas as telas:

     index.html         envio do gabarito + prova e início da correção
     resultado.html     visualização da correção devolvida pelo agente
     historico.html     correções antigas (exige login)
     configuracoes.html gerenciamento da chave da API do Gemini (BYOK)
     ajuda.html         guia passo a passo para criar a chave do Gemini
     login.html         entrar / criar conta

   Cada página declara qual é em <body data-page="...">.
   A API fica no mesmo endereço do site; para hospedar o front em outro lugar,
   defina antes deste script:  window.FEEDBACKAI_CONFIG = { API_BASE: 'https://minha-api.com' }
   ========================================================================== */
(() => {
  'use strict';

  const CONFIG = {
    API_BASE: '',
    TIPOS_ACEITOS: ['.pdf', '.txt', '.png'], // mesma lista do backend (feedbackai/config.py)
    TAMANHO_MAX_MB: 20,                      // idem (Settings.tamanho_max_arquivo_mb)
    TIMEOUT_MS: 5 * 60 * 1000,
    ...(window.FEEDBACKAI_CONFIG || {}),
  };

  const PAGINAS = {
    home: 'index.html',
    login: 'login.html',
    resultado: 'resultado.html',
    historico: 'historico.html',
    configuracoes: 'configuracoes.html',
    ajuda: 'ajuda.html',
  };

  /* ==========================================================================
     1. UTILITÁRIOS
     ========================================================================== */
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ESC[c]);
  const erro = (mensagem, tipo = 'app', status) => Object.assign(new Error(mensagem), { tipo, status });
  const semAcento = (s) => String(s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

  /** Cria elementos sem innerHTML: o texto vindo da IA nunca vira HTML. */
  function h(tag, attrs = {}, ...filhos) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === false || v == null) continue;
      if (k === 'class') n.className = v;
      else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : v);
    }
    for (const f of filhos.flat()) {
      if (f == null || f === false) continue;
      n.append(f.nodeType ? f : document.createTextNode(String(f)));
    }
    return n;
  }
  const ic = (nome) => h('i', { class: `fa-solid ${nome}`, 'aria-hidden': 'true' });

  const fmtData = (iso) => {
    const d = new Date(iso);
    return isNaN(d) ? '' : d.toLocaleString('pt-BR', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  };
  const fmtBytes = (b) => (b < 1024 ? `${b} B` : b < 1048576 ? `${Math.round(b / 1024)} KB` : `${(b / 1048576).toFixed(1)} MB`);
  const fmtTempo = (ms) => {
    const s = Math.floor(ms / 1000);
    return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`;
  };
  const recorte = (t, n) => {
    const s = String(t || '').replace(/[*_`#]/g, '').replace(/\s+/g, ' ').trim();
    return s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : s;
  };
  const lerJSON = (s, padrao = null) => { try { return s ? JSON.parse(s) : padrao; } catch { return padrao; } };

  // Armazenamento com fallback em memória (alguns modos anônimos bloqueiam).
  const memoria = {};
  const local = {
    get(k) { try { return localStorage.getItem(k); } catch { return memoria[k] ?? null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { memoria[k] = v; } },
    del(k) { try { localStorage.removeItem(k); } catch { delete memoria[k]; } },
  };
  const aba = {
    get(k) { try { return sessionStorage.getItem(k); } catch { return memoria['s:' + k] ?? null; } },
    set(k, v) { try { sessionStorage.setItem(k, v); } catch { memoria['s:' + k] = v; } },
  };

  function toast(msg, tipo = 'info') {
    let c = $('.toasts');
    if (!c) { c = h('div', { class: 'toasts', 'aria-live': 'polite' }); document.body.append(c); }
    const t = h('div', { class: `toast ${tipo === 'erro' ? 'error' : ''}`, role: tipo === 'erro' ? 'alert' : 'status' }, msg);
    c.append(t);
    setTimeout(() => t.remove(), tipo === 'erro' ? 8000 : 4000);
  }

  const urlLogin = (voltarPara = location.href) => `${PAGINAS.login}?next=${encodeURIComponent(voltarPara)}`;

  /** Só volta para o mesmo site (evita redirecionamento aberto). */
  function proximoSeguro() {
    const n = new URLSearchParams(location.search).get('next');
    if (!n) return PAGINAS.home;
    try {
      const u = new URL(n, location.href);
      return u.origin === location.origin ? u.href : PAGINAS.home;
    } catch { return PAGINAS.home; }
  }

  /** Markdown mínimo e seguro: escapa tudo antes de formatar. */
  function md(texto) {
    const inline = (s) => esc(s)
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>');
    let html = '', lista = null, para = [], codigo = null;
    const fechaPara = () => { if (para.length) { html += `<p>${inline(para.join(' '))}</p>`; para = []; } };
    const fechaLista = () => { if (lista) { html += `</${lista}>`; lista = null; } };
    const abreLista = (tipo) => { fechaPara(); if (lista !== tipo) { fechaLista(); html += `<${tipo}>`; lista = tipo; } };

    for (const l of String(texto ?? '').replace(/\r/g, '').split('\n')) {
      if (/^\s*```/.test(l)) {
        if (codigo === null) { fechaPara(); fechaLista(); codigo = []; }
        else { html += `<pre><code>${esc(codigo.join('\n'))}</code></pre>`; codigo = null; }
        continue;
      }
      if (codigo !== null) { codigo.push(l); continue; }
      let m;
      if (!l.trim()) { fechaPara(); fechaLista(); continue; }
      if ((m = l.match(/^(#{1,4})\s+(.*)$/))) {
        fechaPara(); fechaLista();
        const n = Math.min(m[1].length + 2, 6);
        html += `<h${n}>${inline(m[2])}</h${n}>`; continue;
      }
      if ((m = l.match(/^\s*[-*•]\s+(.*)$/))) { abreLista('ul'); html += `<li>${inline(m[1])}</li>`; continue; }
      if ((m = l.match(/^\s*\d+[.)]\s+(.*)$/))) { abreLista('ol'); html += `<li>${inline(m[1])}</li>`; continue; }
      fechaLista();
      para.push(l.trim());
    }
    if (codigo !== null) html += `<pre><code>${esc(codigo.join('\n'))}</code></pre>`;
    fechaPara(); fechaLista();
    return html;
  }
  const blocoMd = (texto) => { const d = h('div', { class: 'md' }); d.innerHTML = md(texto); return d; };

  /* ==========================================================================
     2. API
     ========================================================================== */
  const SESSAO_KEY = 'fb:sessao';
  const Sessao = {
    get() { return lerJSON(local.get(SESSAO_KEY)); },
    usuario() { return this.get()?.usuario || null; },
    salvar(s) { local.set(SESSAO_KEY, JSON.stringify(s)); },
    limpar() { local.del(SESSAO_KEY); aba.set('fb:ultimo', ''); },
  };

  function mensagemDeErro(dados, status) {
    const d = dados && typeof dados === 'object' ? dados.detail : null;
    if (typeof d === 'string' && d.trim()) return d;
    if (status === 401) return 'Sua sessão expirou. Entre novamente.';
    if (status === 413) return 'O arquivo é grande demais para o servidor.';
    if (status >= 500) return 'O servidor teve um problema ao processar o pedido. Tente de novo em instantes.';
    return `O servidor respondeu com erro ${status}.`;
  }

  async function http(caminho, { method = 'GET', body, form = false, signal, auth = true } = {}) {
    const headers = {};
    const s = Sessao.get();
    if (auth && s?.token) headers.Authorization = `Bearer ${s.token}`;
    if (body && !form) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(body); }

    let r;
    try {
      r = await fetch(CONFIG.API_BASE.replace(/\/$/, '') + caminho, { method, headers, body, signal });
    } catch (e) {
      if (e.name === 'AbortError') throw erro('Operação cancelada.', 'abortado');
      throw erro('Não consegui falar com o servidor. Confira se ele está no ar e tente de novo.', 'rede');
    }
    const texto = await r.text();
    let dados = texto;
    try { dados = texto ? JSON.parse(texto) : null; } catch { /* resposta não-JSON */ }

    if (!r.ok) {
      const expirou = r.status === 401 && auth && s?.token;
      if (expirou) Sessao.limpar();
      throw erro(mensagemDeErro(dados, r.status), r.status === 401 && auth ? 'auth' : 'http', r.status);
    }
    return dados;
  }

  const Auth = {
    async registrar({ nome, email, senha }) {
      if (!nome.trim()) throw erro('Informe seu nome.', 'validacao');
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) throw erro('Digite um e-mail válido, como nome@escola.com.', 'validacao');
      if (senha.length < 8) throw erro('A senha precisa ter pelo menos 8 caracteres.', 'validacao');
      Sessao.salvar(await http('/api/auth/registro', { method: 'POST', body: { nome, email, senha }, auth: false }));
    },
    async entrar({ email, senha }) {
      if (!email.trim() || !senha) throw erro('Digite e-mail e senha.', 'validacao');
      Sessao.salvar(await http('/api/auth/login', { method: 'POST', body: { email, senha }, auth: false }));
    },
    async sair() {
      try { await http('/api/auth/logout', { method: 'POST' }); } catch { /* sai localmente de qualquer jeito */ }
      Sessao.limpar();
    },
    /** Confirma com o servidor se o token ainda vale. Devolve false se expirou. */
    async verificar() {
      if (!Sessao.get()?.token) return false;
      try {
        const r = await http('/api/auth/me');
        Sessao.salvar({ ...Sessao.get(), usuario: r.usuario });
        return true;
      } catch (e) {
        return e.tipo === 'rede'; // sem rede: mantém o que tinha
      }
    },
  };

  const Historico = {
    listar: () => http('/api/historico'),
    obter: (id) => http(`/api/historico/${encodeURIComponent(id)}`),
    salvar: (d) => http('/api/historico', { method: 'POST', body: { titulo: d.titulo, arquivos: d.arquivos, avaliacao: d.avaliacao, avisos: d.avisos } }),
    remover: (id) => http(`/api/historico/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  };

  const ChaveAPI = {
    status: () => http('/api/configuracoes/chave'),
    salvar: (api_key, testar_antes = true) =>
      http('/api/configuracoes/chave', { method: 'POST', body: { api_key, testar_antes } }),
    testar: (api_key = '') =>
      http('/api/configuracoes/chave/testar', { method: 'POST', body: api_key ? { api_key } : {} }),
    remover: () => http('/api/configuracoes/chave', { method: 'DELETE' }),
  };

  function enviarCorrecao({ gabarito, prova, signal }) {
    const fd = new FormData();
    fd.append('gabarito', gabarito, gabarito.name);
    fd.append('prova', prova, prova.name);
    return http('/api/corrigir', { method: 'POST', body: fd, form: true, signal });
  }

  /* ==========================================================================
     3. ESTRUTURA COMUM (menu lateral, conta, topbar)
     ========================================================================== */
  function pintarUsuario() {
    const u = Sessao.usuario();
    const avatar = $('[data-user-avatar]');
    if (avatar) { avatar.replaceChildren(u ? (u.nome || u.email).charAt(0).toUpperCase() : ic('fa-user')); }
    const nome = $('[data-user-name]'); if (nome) nome.textContent = u ? u.nome : 'Visitante';
    const papel = $('[data-user-role]'); if (papel) papel.textContent = u ? u.email : 'Entre para guardar o histórico';
  }

  let menuAberto = null;
  function fecharMenuConta(devolverFoco = false) {
    if (!menuAberto) return;
    const { el, gatilho } = menuAberto;
    el.remove(); gatilho.setAttribute('aria-expanded', 'false'); menuAberto = null;
    if (devolverFoco) gatilho.focus();
  }

  function abrirMenuConta(gatilho) {
    if (menuAberto?.gatilho === gatilho) { fecharMenuConta(true); return; }
    fecharMenuConta();
    const u = Sessao.usuario();
    const itens = u
      ? [
          h('p', {}, u.email),
          h('a', { href: PAGINAS.historico, role: 'menuitem' }, ic('fa-clock-rotate-left'), 'Histórico'),
          h('a', { href: PAGINAS.configuracoes, role: 'menuitem' }, ic('fa-gear'), 'Configurações'),
          h('button', { type: 'button', role: 'menuitem', onclick: async () => { await Auth.sair(); location.href = PAGINAS.home; } }, ic('fa-right-from-bracket'), 'Sair'),
        ]
      : [
          h('a', { href: urlLogin(), role: 'menuitem' }, ic('fa-right-to-bracket'), 'Entrar'),
          h('a', { href: urlLogin() + '#criar', role: 'menuitem' }, ic('fa-user-plus'), 'Criar conta'),
        ];
    const el = h('div', { class: 'account-menu', role: 'menu' }, ...itens);
    document.body.append(el);

    const r = gatilho.getBoundingClientRect();
    el.style.left = `${Math.max(8, Math.min(r.left, innerWidth - el.offsetWidth - 8))}px`;
    if (r.top > innerHeight / 2) el.style.bottom = `${innerHeight - r.top + 8}px`; else el.style.top = `${r.bottom + 8}px`;
    gatilho.setAttribute('aria-expanded', 'true');
    menuAberto = { el, gatilho };
    $('a, button', el)?.focus();
  }

  function montarEstrutura() {
    pintarUsuario();

    $$('[data-action="nova"]').forEach((b) => b.addEventListener('click', () => { location.href = PAGINAS.home; }));
    $$('[data-account-menu]').forEach((b) => b.addEventListener('click', (e) => { e.stopPropagation(); abrirMenuConta(b); }));
    document.addEventListener('click', (e) => { if (menuAberto && !menuAberto.el.contains(e.target)) fecharMenuConta(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') fecharMenuConta(true); });

    // Menu enxuto do celular (o menu lateral some em telas pequenas).
    const atual = document.body.dataset.page;
    const mapaPaginas = {
      [PAGINAS.home]: 'home',
      [PAGINAS.historico]: 'historico',
      [PAGINAS.configuracoes]: 'configuracoes',
      [PAGINAS.ajuda]: 'ajuda',
    };
    $$('.mobile-nav a').forEach((a) => {
      const aqui = mapaPaginas[a.getAttribute('href')] === atual;
      if (aqui) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });

    // Confere o token em segundo plano; se venceu, o menu volta ao estado "visitante".
    Auth.verificar().then((ok) => { if (!ok) pintarUsuario(); });
  }

  function confirmar({ titulo, texto, rotuloOk }) {
    return new Promise((resolve) => {
      const dlg = h('dialog', { class: 'confirm-dialog', 'aria-labelledby': 'dlg-titulo' },
        h('h2', { id: 'dlg-titulo' }, titulo), h('p', {}, texto),
        h('div', { class: 'actions' },
          h('button', { type: 'button', class: 'btn btn-ghost', onclick: () => dlg.close('nao') }, 'Cancelar'),
          h('button', { type: 'button', class: 'btn btn-danger', onclick: () => dlg.close('sim') }, rotuloOk)));
      dlg.addEventListener('close', () => { resolve(dlg.returnValue === 'sim'); dlg.remove(); });
      document.body.append(dlg);
      dlg.showModal();
    });
  }

  function abrirCarregando({ aoCancelar }) {
    const inicio = Date.now();
    const tempo = h('p', { class: 'timer', 'aria-hidden': 'true' }, '0 s');
    const cancelar = h('button', { type: 'button', class: 'btn btn-ghost', onclick: aoCancelar }, 'Cancelar');
    const ov = h('div', { class: 'overlay', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'ov-titulo' },
      h('div', { class: 'overlay-box' },
        h('div', { class: 'spinner', 'aria-hidden': 'true' }),
        h('h2', { id: 'ov-titulo' }, 'Corrigindo a prova'),
        h('p', { role: 'status' }, 'O agente está comparando as respostas com o gabarito. Pode levar alguns instantes — mantenha esta página aberta.'),
        tempo, cancelar));
    ov.addEventListener('keydown', (e) => { if (e.key === 'Tab') { e.preventDefault(); cancelar.focus(); } });
    document.body.append(ov);
    document.body.classList.add('no-scroll');
    cancelar.focus();
    const t = setInterval(() => { tempo.textContent = fmtTempo(Date.now() - inicio); }, 1000);
    return () => { clearInterval(t); ov.remove(); document.body.classList.remove('no-scroll'); };
  }

  /* ==========================================================================
     4. TELA: INÍCIO (upload + iniciar correção)
     ========================================================================== */
  function validarArquivo(f, nome) {
    const quem = nome === 'prova' ? 'da prova do aluno' : 'do gabarito';
    if (!f) return `Selecione o arquivo ${quem}.`;
    const ext = '.' + f.name.split('.').pop().toLowerCase();
    if (!CONFIG.TIPOS_ACEITOS.includes(ext)) {
      return `O formato ${ext} não é aceito. Envie ${CONFIG.TIPOS_ACEITOS.map((t) => t.slice(1).toUpperCase()).join(', ')}.`;
    }
    if (f.size === 0) return 'Este arquivo está vazio.';
    if (f.size > CONFIG.TAMANHO_MAX_MB * 1048576) return `O arquivo passa do limite de ${CONFIG.TAMANHO_MAX_MB} MB.`;
    return '';
  }

  function prepararCampo(card, nome) {
    const zona = $('.drop-zone', card);
    const input = $('input[type=file]', zona);
    const botao = $('.select-file', zona);
    const chip = h('div', { class: 'file-chip', hidden: true });
    const msg = h('p', { class: 'field-error', id: `erro-${nome}`, role: 'alert', hidden: true });
    zona.insertBefore(chip, botao);
    card.append(msg);

    const mostrarErro = (m) => {
      msg.textContent = m; msg.hidden = !m;
      zona.classList.toggle('has-error', !!m);
      if (m) input.setAttribute('aria-describedby', msg.id); else input.removeAttribute('aria-describedby');
    };
    const pintar = () => {
      const f = input.files && input.files[0];
      chip.replaceChildren(); chip.hidden = !f;
      zona.classList.toggle('has-file', !!f);
      botao.textContent = f ? 'Trocar arquivo' : 'Selecionar arquivo';
      if (!f) return;
      chip.append(
        ic('fa-file-lines'),
        h('p', { class: 'file-name', title: f.name }, f.name),
        h('p', { class: 'file-size' }, fmtBytes(f.size)),
        h('button', { type: 'button', 'aria-label': `Remover ${f.name}`, onclick: (e) => { e.stopPropagation(); input.value = ''; mostrarErro(''); pintar(); } }, ic('fa-xmark')));
    };

    botao.addEventListener('click', (e) => { e.stopPropagation(); input.click(); });
    zona.addEventListener('click', (e) => { if (!e.target.closest('button, input')) input.click(); });
    input.addEventListener('change', () => {
      const f = input.files && input.files[0];
      const m = f ? validarArquivo(f, nome) : '';
      if (m) input.value = '';
      mostrarErro(m); pintar();
    });

    ['dragenter', 'dragover'].forEach((ev) => zona.addEventListener(ev, (e) => {
      if (!e.dataTransfer?.types?.includes('Files')) return;
      e.preventDefault(); zona.classList.add('dragover');
    }));
    ['dragleave', 'dragend'].forEach((ev) => zona.addEventListener(ev, () => zona.classList.remove('dragover')));
    zona.addEventListener('drop', (e) => {
      e.preventDefault(); zona.classList.remove('dragover');
      if (!e.dataTransfer?.files?.length) return;
      const dt = new DataTransfer(); dt.items.add(e.dataTransfer.files[0]);
      input.files = dt.files;
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });

    return { input, zona, mostrarErro };
  }

  async function pintarBannerChaveHome() {
    const alvo = $('#banner-chave');
    if (!alvo) return;
    const u = Sessao.usuario();

    if (!u) {
      alvo.hidden = false;
      alvo.replaceChildren(h('div', { class: 'notice notice-warn', role: 'note' },
        h('p', {}, ic('fa-key'), ' Cada professor usa sua própria chave da API do Gemini. Entre na sua conta para configurar a sua.'),
        h('div', { class: 'actions' },
          h('a', { class: 'btn btn-ghost btn-sm', href: PAGINAS.ajuda }, 'Como criar chave'),
          h('a', { class: 'btn btn-sm', href: urlLogin(PAGINAS.configuracoes) }, 'Entrar e configurar'))));
      return;
    }

    try {
      const st = await ChaveAPI.status();
      alvo.hidden = false;
      if (st.configurada) {
        alvo.replaceChildren(h('div', { class: 'notice notice-ok', role: 'status' },
          h('p', {}, ic('fa-circle-check'), ` Chave do Gemini ativa (${st.chave_mascarada}).`),
          h('a', { class: 'btn btn-ghost btn-sm', href: PAGINAS.configuracoes }, 'Gerenciar chave')));
      } else {
        alvo.replaceChildren(h('div', { class: 'notice notice-warn', role: 'note' },
          h('p', {}, ic('fa-triangle-exclamation'), ' Você ainda não cadastrou sua chave da API do Gemini.'),
          h('div', { class: 'actions' },
            h('a', { class: 'btn btn-ghost btn-sm', href: PAGINAS.ajuda }, 'Passo a passo'),
            h('a', { class: 'btn btn-sm', href: PAGINAS.configuracoes }, 'Configurar chave'))));
      }
    } catch {
      // Silencioso se o servidor estiver offline; o erro será exibido no envio.
    }
  }

  function iniciarHome() {
    pintarBannerChaveHome();

    const campos = {
      gabarito: prepararCampo($('.upload-card[data-field="gabarito"]'), 'gabarito'),
      prova: prepararCampo($('.upload-card[data-field="prova"]'), 'prova'),
    };
    const botao = $('[data-action="corrigir"]');
    // Evita o navegador abrir o arquivo se ele for solto fora das áreas de upload.
    ['dragover', 'drop'].forEach((ev) => window.addEventListener(ev, (e) => { if (e.dataTransfer?.types?.includes('Files')) e.preventDefault(); }));

    let ocupado = false;
    botao.addEventListener('click', async () => {
      if (ocupado) return;

      let primeiro = null;
      for (const [nome, c] of Object.entries(campos)) {
        const m = validarArquivo(c.input.files && c.input.files[0], nome);
        c.mostrarErro(m);
        if (m && !primeiro) primeiro = c;
      }
      if (primeiro) { primeiro.zona.scrollIntoView({ block: 'center', behavior: 'smooth' }); return; }

      const gabarito = campos.gabarito.input.files[0];
      const prova = campos.prova.input.files[0];
      const ctrl = new AbortController();
      let estourou = false;
      const timer = setTimeout(() => { estourou = true; ctrl.abort(); }, CONFIG.TIMEOUT_MS);
      ocupado = true; botao.disabled = true;
      const fechar = abrirCarregando({ aoCancelar: () => ctrl.abort() });

      try {
        const dados = await enviarCorrecao({ gabarito, prova, signal: ctrl.signal });
        aba.set('fb:ultimo', JSON.stringify(dados));
        location.href = dados.id != null ? `${PAGINAS.resultado}?id=${encodeURIComponent(dados.id)}` : `${PAGINAS.resultado}?tmp=1`;
      } catch (e) {
        fechar();
        ocupado = false; botao.disabled = false;
        if (e.tipo === 'abortado' && estourou) toast('A correção demorou mais que o limite e foi interrompida. Tente de novo.', 'erro');
        else if (e.tipo === 'abortado') toast('Correção cancelada.');
        else toast(e.message, 'erro');
      } finally {
        clearTimeout(timer);
      }
    });
  }

  /* ==========================================================================
     5. TELA: RESULTADO
        Formato esperado (schemas/avaliacao.py → AvaliacaoQuestao):
        nota (0–100), resumo_geral, itens[{questao,status,resposta_aluno,
        resposta_esperada,explicacao_erro,correcao_detalhada}],
        conteudos_para_rever[], fontes_sugeridas[{topico,sugestao}]
     ========================================================================== */
  const STATUS = {
    correto: { rotulo: 'Correto', icone: 'fa-circle-check', plural: ['correto', 'corretos'], legenda: 'ok', barra: 'seg-correto' },
    parcialmente_correto: { rotulo: 'Parcial', icone: 'fa-circle-half-stroke', plural: ['parcial', 'parciais'], legenda: 'mid', barra: 'seg-parcial' },
    incorreto: { rotulo: 'Incorreto', icone: 'fa-circle-xmark', plural: ['incorreto', 'incorretos'], legenda: 'bad', barra: 'seg-incorreto' },
  };
  const statusDe = (s) => STATUS[s] || { rotulo: 'Sem classificação', icone: 'fa-circle', plural: ['sem classificação', 'sem classificação'], legenda: '', barra: '' };
  const plural = (n, [s, p]) => `${n} ${n === 1 ? s : p}`;
  const ORDEM = ['correto', 'parcialmente_correto', 'incorreto'];

  const DEMO = {
    id: null, titulo: 'Marina Costa — Equações do 2º grau (exemplo)', criado_em: new Date().toISOString(),
    arquivos: { prova: 'matematica_prova_aluno.txt', gabarito: 'matematica_gabarito.txt' },
    avisos: [],
    avaliacao: {
      nota: 75,
      resumo_geral: 'Marina domina a fórmula de Bhaskara e resolveu bem a primeira questão. Na questão 2 faltou a raiz negativa, e na 3 a conclusão sobre as raízes ficou imprecisa.',
      itens: [
        { questao: 'Questão 1', status: 'correto', resposta_aluno: 'x = 3 ou x = 2, por Bhaskara com Δ = 1.', resposta_esperada: 'x = 2 ou x = 3', explicacao_erro: null, correcao_detalhada: null },
        { questao: 'Questão 2', status: 'parcialmente_correto', resposta_aluno: 'x² = 4, logo x = 2.', resposta_esperada: 'x = 2 ou x = -2', explicacao_erro: 'A técnica está certa, mas a resposta ficou incompleta: faltou a raiz **negativa**.', correcao_detalhada: 'x² = 4\nx = ±√4\nx = 2 ou x = -2' },
        { questao: 'Questão 3', status: 'parcialmente_correto', resposta_aluno: 'Δ = 0, "só tem uma raiz", x = -1.', resposta_esperada: 'x = -1 (raiz dupla)', explicacao_erro: 'O valor de x está certo. Com Δ = 0 existem **duas raízes reais iguais** (raiz dupla), e não apenas uma.', correcao_detalhada: 'Δ = 2² − 4·1·1 = 0\nx = −2/2 = −1\nComo Δ = 0, a raiz é dupla.' },
      ],
      conteudos_para_rever: ['Raízes de x² = k (duas soluções: positiva e negativa)', 'Classificação das raízes pelo discriminante (Δ)'],
      fontes_sugeridas: [{ topico: 'Equações do 2º grau incompletas', sugestao: 'Capítulo de equações do 2º grau em um livro de Matemática do 9º ano' }],
    },
  };

  function textoPlano(d) {
    const a = d.avaliacao;
    const l = [d.titulo, `Nota: ${a.nota} de 100`, '', a.resumo_geral];
    for (const i of a.itens || []) {
      l.push('', `${i.questao}: ${statusDe(i.status).rotulo}`);
      if (i.explicacao_erro) l.push(i.explicacao_erro);
    }
    if (a.conteudos_para_rever?.length) l.push('', 'Conteúdos para rever:', ...a.conteudos_para_rever.map((c) => `- ${c}`));
    if (a.fontes_sugeridas?.length) l.push('', 'Fontes sugeridas:', ...a.fontes_sugeridas.map((f) => `- ${f.topico}: ${f.sugestao}`));
    return l.join('\n');
  }

  async function copiar(texto) {
    try { await navigator.clipboard.writeText(texto); return true; } catch {
      const t = h('textarea', { style: 'position:fixed;opacity:0' }); t.value = texto;
      document.body.append(t); t.select();
      let ok = false; try { ok = document.execCommand('copy'); } catch { /* sem permissão */ }
      t.remove(); return ok;
    }
  }

  function cartaoItem(i) {
    const s = statusDe(i.status);
    const caixa = (titulo, texto) => (texto ? h('div', { class: 'answer-box' }, h('h4', {}, titulo), h('p', { class: 'plain' }, texto)) : null);
    const temRespostas = i.resposta_aluno || i.resposta_esperada;
    return h('details', { class: `item ${i.status}`, 'data-status': i.status, open: i.status !== 'correto' },
      h('summary', {},
        h('span', { class: 'item-name' }, i.questao),
        h('span', { class: `badge ${i.status}` }, ic(s.icone), s.rotulo),
        ic('fa-chevron-down chevron')),
      h('div', { class: 'item-body' },
        temRespostas ? h('div', { class: 'answers' }, caixa('Resposta do aluno', i.resposta_aluno), caixa('Resposta esperada', i.resposta_esperada)) : null,
        i.explicacao_erro ? h('div', { class: 'callout' }, h('h4', {}, 'O que ajustar'), blocoMd(i.explicacao_erro)) : null,
        i.correcao_detalhada ? h('details', { class: 'steps' }, h('summary', {}, 'Ver resolução passo a passo'), blocoMd(i.correcao_detalhada)) : null));
  }

  function secaoItens(itens) {
    const lista = h('div', { class: 'items' }, ...itens.map(cartaoItem));
    const vazio = h('p', { class: 'loading', hidden: true }, 'Nenhuma questão neste filtro.');
    const presentes = ORDEM.filter((k) => itens.some((i) => i.status === k));
    const filtros = h('div', { class: 'filters', role: 'group', 'aria-label': 'Filtrar questões' });

    const aplicar = (chave) => {
      $$('button', filtros).forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.filtro === chave)));
      let visiveis = 0;
      $$('.item', lista).forEach((d) => { const ok = chave === 'todas' || d.dataset.status === chave; d.hidden = !ok; if (ok) visiveis++; });
      vazio.hidden = visiveis > 0;
    };
    const chip = (chave, rotulo) => h('button', { type: 'button', 'data-filtro': chave, 'aria-pressed': chave === 'todas' ? 'true' : 'false', onclick: () => aplicar(chave) }, rotulo);
    filtros.append(chip('todas', `Todas (${itens.length})`), ...presentes.map((k) => chip(k, `${statusDe(k).rotulo} (${itens.filter((i) => i.status === k).length})`)));

    const alternar = (abrir) => $$('.item:not([hidden])', lista).forEach((d) => { d.open = abrir; });
    return h('section', {},
      h('div', { class: 'section-title' },
        h('h2', {}, 'Questão por questão'),
        h('div', { class: 'actions' },
          h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => alternar(true) }, 'Abrir todas'),
          h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => alternar(false) }, 'Fechar todas'))),
      presentes.length > 1 ? filtros : null, lista, vazio);
  }

  function cartaoNota(a) {
    const itens = a.itens || [];
    const info = h('div', { class: 'score-info' });
    if (itens.length) {
      const cont = Object.fromEntries(ORDEM.map((k) => [k, itens.filter((i) => i.status === k).length]));
      const desc = ORDEM.filter((k) => cont[k]).map((k) => plural(cont[k], statusDe(k).plural)).join(', ');
      const barra = h('div', { class: 'status-bar', role: 'img', 'aria-label': `${itens.length} questões: ${desc}` },
        ...ORDEM.filter((k) => cont[k]).map((k) => h('span', { class: statusDe(k).barra, style: `flex:${cont[k]}` })));
      info.append(
        h('h2', {}, `${itens.length} ${itens.length === 1 ? 'questão avaliada' : 'questões avaliadas'}`),
        h('p', {}, 'A nota considera o peso de cada questão informado no gabarito.'),
        barra,
        h('ul', { class: 'legend' }, ...ORDEM.filter((k) => cont[k]).map((k) => h('li', { class: statusDe(k).legenda }, ic(statusDe(k).icone), plural(cont[k], statusDe(k).plural)))));
    } else {
      info.append(h('h2', {}, a.nota === 100 ? 'Nota máxima' : 'Sem detalhamento por questão'),
        h('p', {}, a.nota === 100 ? 'Todas as questões foram respondidas corretamente.' : 'O agente não detalhou questões nesta correção. Leia o resumo abaixo.'));
    }
    return h('section', { class: 'card score-card', 'aria-label': 'Nota' },
      h('div', { class: 'score-ring', style: `--pct:${a.nota}`, role: 'img', 'aria-label': `Nota ${a.nota} de 100` },
        h('div', { class: 'score-value' }, h('strong', {}, a.nota), h('small', {}, 'de 100'))),
      info);
  }

  function renderResultado(raiz, d, { aoSalvar }) {
    const a = d.avaliacao;
    raiz.replaceChildren();
    document.title = `${d.titulo} · FeedbackAÍ`;

    raiz.append(h('header', { class: 'result-header' },
      h('div', {},
        h('h1', {}, d.titulo),
        h('p', { class: 'result-meta' },
          d.criado_em ? h('span', {}, ic('fa-calendar'), fmtData(d.criado_em)) : null,
          d.arquivos?.prova ? h('span', {}, ic('fa-user-graduate'), d.arquivos.prova) : null,
          d.arquivos?.gabarito ? h('span', {}, ic('fa-graduation-cap'), d.arquivos.gabarito) : null)),
      h('div', { class: 'actions' },
        h('a', { class: 'btn', href: PAGINAS.home }, ic('fa-plus'), 'Nova correção'),
        h('button', { type: 'button', class: 'btn btn-ghost', onclick: async () => toast((await copiar(textoPlano(d))) ? 'Feedback copiado.' : 'Não foi possível copiar.') }, ic('fa-copy'), 'Copiar feedback'),
        h('button', { type: 'button', class: 'btn btn-ghost', onclick: () => window.print() }, ic('fa-print'), 'Imprimir ou salvar em PDF'))));

    if (d.id == null) {
      const logado = !!Sessao.usuario();
      raiz.append(h('div', { class: 'notice', role: 'note' },
        h('p', {}, logado ? 'Esta correção ainda não está no seu histórico.' : 'Entre na sua conta para guardar esta correção e consultá-la depois.'),
        logado
          ? h('button', { type: 'button', class: 'btn btn-sm', onclick: async (e) => {
              const b = e.currentTarget; b.disabled = true;
              try { await aoSalvar(); toast('Correção salva no histórico.'); }
              catch (err) { b.disabled = false; if (err.tipo === 'auth') location.href = urlLogin(); else toast(err.message, 'erro'); }
            } }, ic('fa-floppy-disk'), 'Salvar no histórico')
          : h('a', { class: 'btn btn-sm', href: urlLogin() }, 'Entrar para salvar')));
    }

    raiz.append(cartaoNota(a));
    raiz.append(h('section', { class: 'card' }, h('h2', {}, 'Resumo geral'), blocoMd(a.resumo_geral)));
    if (a.itens?.length) raiz.append(secaoItens(a.itens));

    const revisar = a.conteudos_para_rever || [], fontes = a.fontes_sugeridas || [];
    if (revisar.length || fontes.length) {
      raiz.append(h('div', { class: 'section-title' }, h('h2', {}, 'Para estudar')));
      raiz.append(h('div', { class: 'review-grid' },
        revisar.length ? h('section', { class: 'card' }, h('h2', {}, 'Conteúdos para rever'),
          h('ul', { class: 'topic-list' }, ...revisar.map((c) => h('li', {}, ic('fa-bookmark'), c)))) : null,
        fontes.length ? h('section', { class: 'card' }, h('h2', {}, 'Fontes sugeridas'),
          h('ul', { class: 'source-list' }, ...fontes.map((f) => h('li', {}, h('strong', {}, f.topico), h('span', {}, f.sugestao))))) : null));
    }

    if (d.avisos?.length) {
      raiz.append(h('details', { class: 'card warnings' },
        h('summary', {}, `Avisos de consistência (${d.avisos.length})`),
        h('ul', {}, ...d.avisos.map((x) => h('li', {}, x)))));
    }
  }

  async function iniciarResultado() {
    const raiz = $('#resultado');
    const params = new URLSearchParams(location.search);
    const id = params.get('id');

    // Ao imprimir, abre todas as questões visíveis para o PDF sair completo.
    window.addEventListener('beforeprint', () => $$('.item:not([hidden])').forEach((d) => { d.dataset.eraAberta = d.open ? '1' : '0'; d.open = true; }));
    window.addEventListener('afterprint', () => $$('.item').forEach((d) => { if (d.dataset.eraAberta) d.open = d.dataset.eraAberta === '1'; }));

    const estado = (titulo, texto, acao) => raiz.replaceChildren(h('div', { class: 'empty-state' }, h('h2', {}, titulo), h('p', {}, texto), acao));

    if (params.has('demo')) { renderResultado(raiz, structuredClone(DEMO), { aoSalvar: async () => {} }); return; }

    let dados = lerJSON(aba.get('fb:ultimo'));
    const bate = dados && (params.has('tmp') ? dados.id == null : String(dados.id) === String(id));
    if (!bate) dados = null;

    if (!dados) {
      if (!id) { estado('Nenhuma correção por aqui', 'Envie um gabarito e uma prova para ver o resultado.', h('a', { class: 'btn', href: PAGINAS.home }, 'Nova correção')); return; }
      if (!Sessao.usuario()) { estado('Entre para ver esta correção', 'As correções antigas ficam disponíveis só para quem as criou.', h('a', { class: 'btn', href: urlLogin() }, 'Entrar')); return; }
      try { dados = await Historico.obter(id); }
      catch (e) {
        if (e.tipo === 'auth') { location.href = urlLogin(); return; }
        estado(e.status === 404 ? 'Correção não encontrada' : 'Não foi possível abrir a correção', e.message, h('a', { class: 'btn', href: PAGINAS.historico }, 'Voltar ao histórico'));
        return;
      }
    }

    const aoSalvar = async () => {
      const salvo = await Historico.salvar(dados);
      dados = { ...dados, id: salvo.id, criado_em: salvo.criado_em };
      aba.set('fb:ultimo', JSON.stringify(dados));
      history.replaceState(null, '', `${PAGINAS.resultado}?id=${encodeURIComponent(dados.id)}`);
      renderResultado(raiz, dados, { aoSalvar });
    };
    renderResultado(raiz, dados, { aoSalvar });
  }

  /* ==========================================================================
     6. TELA: HISTÓRICO
     ========================================================================== */
  async function iniciarHistorico() {
    const raiz = $('#historico');
    const busca = $('#busca');
    if (!Sessao.usuario()) { location.replace(urlLogin()); return; }

    let itens = [];
    const desenhar = () => {
      const q = semAcento(busca.value);
      const filtrados = itens.filter((i) => !q || semAcento(`${i.titulo} ${i.resumo}`).includes(q));
      raiz.replaceChildren();
      if (!itens.length) {
        raiz.append(h('div', { class: 'empty-state' }, h('h2', {}, 'Nenhuma correção salva ainda'),
          h('p', {}, 'Quando você corrigir uma prova logado, ela aparece aqui.'),
          h('a', { class: 'btn', href: PAGINAS.home }, 'Fazer a primeira correção')));
        return;
      }
      if (!filtrados.length) { raiz.append(h('p', { class: 'loading' }, `Nada encontrado para “${busca.value}”.`)); return; }

      raiz.append(h('ul', { class: 'history-list' }, ...filtrados.map((i) => h('li', { class: 'history-item' },
        h('a', { class: 'history-link', href: `${PAGINAS.resultado}?id=${encodeURIComponent(i.id)}` },
          h('div', { class: 'score-ring sm', style: `--pct:${i.nota}`, role: 'img', 'aria-label': `Nota ${i.nota} de 100` },
            h('div', { class: 'score-value' }, h('strong', {}, i.nota), h('small', {}, 'de 100'))),
          h('div', { class: 'history-text' },
            h('h2', {}, i.titulo),
            h('p', { class: 'history-date' }, fmtData(i.criado_em)),
            i.resumo ? h('p', { class: 'history-summary' }, recorte(i.resumo, 160)) : null)),
        h('button', { type: 'button', class: 'btn btn-ghost btn-sm history-delete', 'aria-label': `Excluir ${i.titulo}`,
          onclick: async () => {
            const ok = await confirmar({ titulo: 'Excluir esta correção?', texto: `“${i.titulo}” será removida do seu histórico. Isso não pode ser desfeito.`, rotuloOk: 'Excluir' });
            if (!ok) return;
            try { await Historico.remover(i.id); itens = itens.filter((x) => x.id !== i.id); desenhar(); toast('Correção excluída.'); }
            catch (e) { toast(e.message, 'erro'); }
          } }, ic('fa-trash-can'))))));
    };

    raiz.replaceChildren(h('p', { class: 'loading' }, 'Carregando seu histórico…'));
    try { itens = await Historico.listar(); }
    catch (e) {
      if (e.tipo === 'auth') { location.replace(urlLogin()); return; }
      raiz.replaceChildren(h('div', { class: 'empty-state' }, h('h2', {}, 'Não foi possível carregar o histórico'), h('p', {}, e.message),
        h('button', { type: 'button', class: 'btn', onclick: () => location.reload() }, 'Tentar de novo')));
      return;
    }
    busca.addEventListener('input', desenhar);
    desenhar();
  }

  /* ==========================================================================
     7. TELA: CONFIGURAÇÕES (BYOK — Chave da API do Gemini)
     ========================================================================== */
  async function iniciarConfiguracoes() {
    const raiz = $('#configuracoes-raiz');
    if (!Sessao.usuario()) { location.replace(urlLogin()); return; }

    let estado = { configurada: false, chave_mascarada: null, atualizada_em: null, aviso: null };

    const desenhar = () => {
      raiz.replaceChildren();

      const erroForm = h('p', { class: 'form-error', role: 'alert', hidden: true });
      const feedbackTeste = h('div', { class: 'notice', role: 'status', hidden: true });
      const inputChave = h('input', {
        id: 'gemini-api-key',
        name: 'api_key',
        type: 'password',
        placeholder: estado.configurada ? 'Cole uma nova chave para substituir a atual' : 'Cole aqui sua chave da API do Gemini',
        autocomplete: 'off',
        spellcheck: 'false',
        required: true,
      });
      const btnMostrar = h('button', {
        type: 'button',
        'aria-pressed': 'false',
        onclick: () => {
          const ver = inputChave.type === 'password';
          inputChave.type = ver ? 'text' : 'password';
          btnMostrar.textContent = ver ? 'Ocultar' : 'Mostrar';
          btnMostrar.setAttribute('aria-pressed', String(ver));
        },
      }, 'Mostrar');

      const checkValidar = h('input', { type: 'checkbox', id: 'validar-antes', checked: true });
      const btnSalvar = h('button', { type: 'submit', class: 'btn' }, ic('fa-floppy-disk'), estado.configurada ? 'Atualizar chave' : 'Salvar chave');
      const btnTestarDigitada = h('button', {
        type: 'button',
        class: 'btn btn-ghost',
        onclick: async () => {
          const val = inputChave.value.trim();
          erroForm.hidden = true;
          feedbackTeste.hidden = true;
          if (!val && !estado.configurada) {
            erroForm.textContent = 'Cole uma chave da API do Gemini para testar.';
            erroForm.hidden = false;
            inputChave.focus();
            return;
          }
          btnTestarDigitada.disabled = true;
          const rotulo = btnTestarDigitada.textContent;
          btnTestarDigitada.textContent = 'Testando…';
          try {
            const res = await ChaveAPI.testar(val);
            feedbackTeste.className = 'notice notice-ok';
            feedbackTeste.replaceChildren(h('p', {}, ic('fa-circle-check'), ` ${res.mensagem}`));
            feedbackTeste.hidden = false;
          } catch (e) {
            if (e.tipo === 'auth') { location.replace(urlLogin()); return; }
            erroForm.textContent = e.message;
            erroForm.hidden = false;
          } finally {
            btnTestarDigitada.disabled = false;
            btnTestarDigitada.textContent = rotulo;
          }
        },
      }, ic('fa-vial'), 'Testar conexão');

      const form = h('form', {
        class: 'key-form',
        onsubmit: async (e) => {
          e.preventDefault();
          const val = inputChave.value.trim();
          erroForm.hidden = true;
          feedbackTeste.hidden = true;
          if (!val) {
            erroForm.textContent = 'Cole a chave da API do Gemini antes de salvar.';
            erroForm.hidden = false;
            inputChave.focus();
            return;
          }
          btnSalvar.disabled = true;
          btnTestarDigitada.disabled = true;
          const textoOriginal = btnSalvar.textContent;
          btnSalvar.textContent = checkValidar.checked ? 'Validando e salvando…' : 'Salvando…';
          try {
            estado = await ChaveAPI.salvar(val, checkValidar.checked);
            toast('Chave do Gemini salva com segurança!');
            desenhar();
          } catch (err) {
            if (err.tipo === 'auth') { location.replace(urlLogin()); return; }
            erroForm.textContent = err.message;
            erroForm.hidden = false;
            btnSalvar.disabled = false;
            btnTestarDigitada.disabled = false;
            btnSalvar.textContent = textoOriginal;
          }
        },
      },
        h('div', { class: 'field' },
          h('label', { for: 'gemini-api-key' }, estado.configurada ? 'Substituir chave da API do Gemini' : 'Chave da API do Gemini'),
          h('div', { class: 'password-wrap' }, inputChave, btnMostrar),
          h('span', { class: 'field-hint' }, 'Cole a chave gerada no Google AI Studio ou Google Cloud, sem espaços.')),
        h('label', { class: 'checkbox-row', for: 'validar-antes' },
          checkValidar,
          h('span', {}, 'Validar a chave na API do Gemini antes de salvar')),
        erroForm,
        feedbackTeste,
        h('div', { class: 'actions' }, btnSalvar, btnTestarDigitada));

      // Card principal de configuração da chave
      const cabecalhoCard = h('div', { class: 'key-card-header' },
        h('div', { class: 'card-header', style: 'margin-bottom:0' },
          h('div', { class: 'card-icon teacher' }, ic('fa-key')),
          h('div', {},
            h('h2', { style: 'margin-bottom:4px' }, 'Chave da API do Google Gemini'),
            h('p', {}, 'Usada exclusivamente nas suas correções de provas e atividades'))),
        estado.configurada
          ? h('span', { class: 'badge correto' }, ic('fa-circle-check'), 'Chave ativa')
          : h('span', { class: 'badge parcialmente_correto' }, ic('fa-circle-exclamation'), 'Não configurada'));

      const resumoChaveAtual = estado.configurada
        ? h('div', { class: 'saved-key-box' },
            h('div', { class: 'saved-key-info' },
              h('span', { class: 'field-hint' }, 'Chave armazenada (criptografada no servidor)'),
              h('code', { class: 'masked-key' }, estado.chave_mascarada),
              estado.atualizada_em ? h('span', { class: 'field-hint' }, `Atualizada em ${fmtData(estado.atualizada_em)}`) : null),
            h('button', {
              type: 'button',
              class: 'btn btn-ghost btn-sm danger-outline',
              onclick: async () => {
                const ok = await confirmar({
                  titulo: 'Remover chave do Gemini?',
                  texto: 'Sua chave será apagada do servidor. Você precisará cadastrar outra chave antes de fazer novas correções.',
                  rotuloOk: 'Remover chave',
                });
                if (!ok) return;
                try {
                  await ChaveAPI.remover();
                  estado = { configurada: false, chave_mascarada: null, atualizada_em: null, aviso: null };
                  toast('Chave removida da sua conta.');
                  desenhar();
                } catch (e) {
                  if (e.tipo === 'auth') { location.replace(urlLogin()); return; }
                  toast(e.message, 'erro');
                }
              },
            }, ic('fa-trash-can'), 'Remover chave'))
        : null;

      const avisoRecadastro = estado.aviso
        ? h('div', { class: 'notice notice-warn', role: 'alert' }, h('p', {}, ic('fa-triangle-exclamation'), ` ${estado.aviso}`))
        : null;

      raiz.append(
        h('section', { class: 'card' }, cabecalhoCard, avisoRecadastro, resumoChaveAtual, form),
        h('section', { class: 'card security-card' },
          h('h2', {}, ic('fa-shield-halved'), ' Como protegemos sua chave'),
          h('ul', { class: 'topic-list' },
            h('li', {}, ic('fa-lock'), 'Criptografia autenticada no servidor antes de salvar no banco de dados.'),
            h('li', {}, ic('fa-eye-slash'), 'Após o salvamento, a chave completa nunca retorna para o navegador.'),
            h('li', {}, ic('fa-user-shield'), 'Uso isolado: cada correção utiliza apenas a chave vinculada à sua conta e à sua cota do Google AI Studio.'))));
    };

    try {
      estado = await ChaveAPI.status();
      desenhar();
    } catch (e) {
      if (e.tipo === 'auth') { location.replace(urlLogin()); return; }
      raiz.replaceChildren(h('div', { class: 'empty-state' },
        h('h2', {}, 'Não foi possível carregar as configurações'),
        h('p', {}, e.message),
        h('button', { type: 'button', class: 'btn', onclick: () => location.reload() }, 'Tentar de novo')));
    }
  }

  /* ==========================================================================
     8. TELA: LOGIN
     ========================================================================== */
  function iniciarLogin() {
    const destino = proximoSeguro();
    if (Sessao.usuario()) { location.replace(destino); return; }

    const abas = $$('[data-tab]');
    const paineis = $$('[data-panel]');
    const trocar = (nome) => {
      abas.forEach((a) => { const on = a.dataset.tab === nome; a.setAttribute('aria-selected', String(on)); a.tabIndex = on ? 0 : -1; });
      paineis.forEach((p) => { p.hidden = p.dataset.panel !== nome; });
      $$('.form-error').forEach((e) => { e.hidden = true; });
    };
    abas.forEach((a, i) => {
      a.addEventListener('click', () => trocar(a.dataset.tab));
      a.addEventListener('keydown', (e) => {
        if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
        const prox = abas[(i + (e.key === 'ArrowRight' ? 1 : abas.length - 1)) % abas.length];
        prox.focus(); trocar(prox.dataset.tab);
      });
    });
    if (location.hash === '#criar') trocar('criar');

    $$('[data-toggle-password]').forEach((b) => b.addEventListener('click', () => {
      const campo = b.parentElement.querySelector('input');
      const ver = campo.type === 'password';
      campo.type = ver ? 'text' : 'password';
      b.textContent = ver ? 'Ocultar' : 'Mostrar';
      b.setAttribute('aria-pressed', String(ver));
    }));

    $$('form[data-form]').forEach((form) => form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const msg = $('.form-error', form);
      const botao = $('button[type=submit]', form);
      const dados = Object.fromEntries(new FormData(form).entries());
      msg.hidden = true; botao.disabled = true;
      const rotulo = botao.textContent; botao.textContent = 'Aguarde…';
      try {
        if (form.dataset.form === 'criar') await Auth.registrar(dados); else await Auth.entrar(dados);
        location.href = destino;
      } catch (err) {
        msg.textContent = err.message; msg.hidden = false;
        botao.disabled = false; botao.textContent = rotulo;
      }
    }));
  }

  /* ==========================================================================
     9. INICIALIZAÇÃO
     ========================================================================== */
  function iniciar() {
    const pagina = document.body.dataset.page;
    if (pagina !== 'login') montarEstrutura();
    ({
      home: iniciarHome,
      login: iniciarLogin,
      resultado: iniciarResultado,
      historico: iniciarHistorico,
      configuracoes: iniciarConfiguracoes,
    })[pagina]?.();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar); else iniciar();

  window.FeedbackAI = { CONFIG, Auth, Historico, ChaveAPI, Sessao }; // depuração no console
})();