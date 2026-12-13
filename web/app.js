// Xưởng Giấy: one small module, no build step. Views are rendered from state as HTML strings; actions are delegated
// through data-act attributes; long work runs as server jobs that this page polls.
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const view = $('#view');

const S = {
  status: null, settings: null, projects: [], project: null, step: 'script',
  composer: { idea: '', style: 'papercraft', format: 'reel', duration: 60, tone: 'sausac', ...(JSON.parse(localStorage.getItem('composer') || 'null') || {}) },
  subOn: true,
  ideas: null, trends: { source: 'google', geo: 'VN', items: null, error: null }, sources: null, voices: null,
  jobs: {}, busy: {},
};
const STYLES = {
  papercraft: { name: 'Papercraft', line: 'Cảnh giấy pop-up 3D dựng bằng code. Chạy trên máy thường, không cần GPU.', art: 'pc' },
  giaybo: { name: 'Giấy bồi vẽ tay', line: 'Ảnh AI mềm mịn như giấy bồi (FLUX + Wan2.2 qua ComfyUI). Cần GPU từ 12GB.', art: 'gb' },
};
const FORMATS = { reel: 'Dọc 9:16', '1080p': 'Ngang 16:9', square: 'Vuông 1:1' };
const DURATIONS = [[30, '30 giây'], [60, '1 phút'], [90, '1 phút rưỡi'], [120, '2 phút'], [180, '3 phút']];
const TONES = [['sausac', 'Sâu lắng'], ['camdong', 'Cảm động'], ['hai', 'Hài hước'], ['phieuluu', 'Phiêu lưu'], ['kienthuc', 'Kiến thức']];
if (!DURATIONS.some((d) => d[0] === S.composer.duration)) S.composer.duration = 60;
const STEPS = [['script', 'Kịch bản'], ['voice', 'Lồng tiếng'], ['visual', 'Tạo hình'], ['edit', 'Ghép phim']];

// ------------------------------------------------------------------ plumbing
async function api(method, url, body) {
  const opt = { method, headers: {} };
  if (body instanceof FormData) opt.body = body;
  else if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  const r = await fetch(url, opt);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || `Lỗi ${r.status}`);
  return j;
}
function toast(msg, err = false) {
  const t = document.createElement('div');
  t.className = 'toast' + (err ? ' err' : '');
  t.textContent = msg;
  $('#toasts').append(t);
  setTimeout(() => t.remove(), err ? 9000 : 4200);
}
const fail = (e) => toast(e.message || String(e), true);
const fmtT = (s) => (s == null ? '--' : `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`);
const ago = (ts) => { const d = Date.now() / 1000 - ts; return d < 90 ? 'vừa xong' : d < 3600 ? `${Math.round(d / 60)} phút trước` : d < 86400 ? `${Math.round(d / 3600)} giờ trước` : `${Math.round(d / 86400)} ngày trước`; };
const saveComposer = () => localStorage.setItem('composer', JSON.stringify(S.composer));
async function busy(key, fn) {
  if (S.busy[key]) return;
  S.busy[key] = true; render();
  try { return await fn(); } catch (e) { fail(e); } finally { S.busy[key] = false; render(); }
}

// ------------------------------------------------------------------ router
function route() {
  const h = location.hash.replace(/^#\/?/, '').split('/');
  $$('.nav a').forEach((a) => a.classList.toggle('on', a.dataset.nav === (h[0] === 'trends' ? 'trends' : h[0] === 'p' ? '' : 'home')));
  if (h[0] === 'p' && h[1]) return openProject(h[1], h[2] || 'script');
  S.project = null;
  if (h[0] === 'trends') { S.page = 'trends'; if (!S.trends.items) loadTrends(); }
  else { S.page = 'home'; loadProjects(); if (!S.trends.items) loadTrends(); }
  render();
}
window.addEventListener('hashchange', route);

async function openProject(id, step) {
  S.page = 'studio'; S.step = STEPS.some((s) => s[0] === step) ? step : 'script';
  if (!S.project || S.project.id !== id) {
    S.project = null; render();
    try { S.project = await api('GET', `/api/projects/${id}`); } catch (e) { fail(e); location.hash = '#/'; return; }
    const { jobs } = await api('GET', `/api/jobs?project=${id}`);
    jobs.filter((j) => ['queued', 'running'].includes(j.status)).forEach(trackJob);
  }
  if (S.step === 'voice' && !S.voices) api('GET', '/api/voices').then((v) => { S.voices = v.voices; render(); }).catch(() => {});
  render();
}
const reloadProject = async () => { if (S.project) { S.project = await api('GET', `/api/projects/${S.project.id}`); } };

// ------------------------------------------------------------------ data
const loadSettings = async () => (S.settings = await api('GET', '/api/settings'));
async function loadStatus() {
  try {
    const sp = S.settings ? null : loadSettings();     // quick; the tool check can take seconds when ComfyUI does not answer
    S.status = await api('GET', '/api/status');
    await sp;
    const st = S.status, core = st.ffmpeg && st.vieneu && st.papercraft && st.playwright && st.chrome;
    const pill = $('#envPill');
    pill.className = 'pill ' + (core && st.claude ? 'ok' : 'warn');
    pill.textContent = core && st.claude ? 'Máy sẵn sàng' : 'Thiếu công cụ: xem chi tiết';
  } catch (e) { /* the pill keeps its text */ }
}
async function loadProjects() { try { S.projects = (await api('GET', '/api/projects')).projects; render(); } catch (e) { fail(e); } }
async function loadTrends() {
  const t = S.trends; t.items = null; t.error = null; render();
  try {
    if (!S.sources) S.sources = await api('GET', '/api/trends/sources');
    t.items = (await api('GET', `/api/trends?source=${t.source}&geo=${t.geo}`)).items;
  } catch (e) { t.items = []; t.error = e.message; }
  render();
}

// ------------------------------------------------------------------ jobs
function trackJob(j) {
  S.jobs[j.id] = { ...j, log: [], open: j.kind === 'build' };
  if (!trackJob.timer) trackJob.timer = setInterval(pollJobs, 1300);
  renderConsole();
}
async function pollJobs() {
  const live = Object.values(S.jobs).filter((j) => ['queued', 'running'].includes(j.status));
  if (!live.length) { clearInterval(trackJob.timer); trackJob.timer = null; return; }
  for (const j of live) {
    try {
      const n = await api('GET', `/api/jobs/${j.id}?since=${j.log.length}`);
      const log = j.log.concat(n.log || []), moved = j.kind === 'auto' && n.stage !== j.stage;
      if ((n.log || []).length || !j.heard) j.heard = Date.now();
      Object.assign(j, n, { log });
      if (moved && S.project && j.project === S.project.id) { await reloadProject(); render(); }
      if (!['queued', 'running'].includes(n.status)) onJobEnd(j);
    } catch (e) { j.status = 'error'; j.error = 'Mất kết nối với máy chủ.'; }
  }
  renderConsole();
}
async function onJobEnd(j) {
  if (j.status === 'done') toast(`${j.label}: xong`);
  else if (j.status === 'error') toast(`${j.label}: ${j.error}`, true);
  if (j.project === '_voices') { S.voices = (await api('GET', '/api/voices')).voices; const v = S.voices.find((x) => 'preview:' + x.id === j.kind); if (v?.preview) new Audio(v.preview + '?t=' + Date.now()).play(); render(); return; }
  if (S.project && j.project === S.project.id) { await reloadProject(); render(); }
}
async function startJob(url, body = {}) {
  try { trackJob(await api('POST', url, body)); render(); return true; } catch (e) { fail(e); return false; }
}
// What the user typed for the director (script note, build note, change request), per project. It lives here, not in the
// page, because the page is redrawn often and a redraw must never lose it.
const noteKey = (kind) => `${S.project?.id || ''}:${kind}`;
const note = (kind) => (S.notes ||= {})[noteKey(kind)] || '';
const setNote = (kind, v) => { (S.notes ||= {})[noteKey(kind)] = v; };
const jobRunning = (kind) => Object.values(S.jobs).some((j) => (j.kind === kind || (j.kind === 'auto' && j.stage === kind)) && S.project && j.project === S.project.id && ['queued', 'running'].includes(j.status));
// A build goes silent for minutes while the director writes a long file; say so instead of looking frozen.
const quiet = (j) => (j.kind === 'build' && j.status === 'running' && j.heard && Date.now() - j.heard > 40000
  ? `Đạo diễn đang suy nghĩ và viết mã cảnh (im lặng ${Math.round((Date.now() - j.heard) / 60000) || 1} phút, vẫn đang chạy)…` : '');
function renderConsole() {
  const host = $('#console');
  if (!host) return;
  const js = Object.values(S.jobs).filter((j) => S.project && j.project === S.project.id).sort((a, b) => b.started - a.started).slice(0, 2);
  host.innerHTML = js.map((j) => {
    const live = ['queued', 'running'].includes(j.status);
    return `<section class="sheet console ${j.status}">
      <div class="bar">${live ? '<span class="spin"></span>' : ''}<span class="tag ${j.status === 'error' ? 'red' : j.status === 'done' ? 'teal' : ''}">${esc(j.label)}</span>
        <span class="msg">${esc(j.status === 'error' ? j.error : quiet(j) || j.message || 'Đang chờ…')}</span>
        <span class="mono muted">${live ? Math.round(j.progress * 100) + '% · ' + fmtT(Date.now() / 1000 - j.started) : ''}</span>
        <button class="btn small ghost" data-act="job-log" data-id="${j.id}">${j.open ? 'Ẩn nhật ký' : 'Nhật ký'}</button>
        ${live ? `<button class="btn small danger" data-act="job-cancel" data-id="${j.id}">Dừng</button>` : ''}</div>
      <div class="progress"><i style="width:${Math.max(live ? 4 : 100, j.progress * 100)}%"></i></div>
      ${j.open ? `<pre data-log="${j.id}">${esc(j.log.slice(-160).join('\n'))}</pre>` : ''}</section>`;
  }).join('');
  $$('pre[data-log]', host).forEach((p) => { p.scrollTop = p.scrollHeight; });
}

// ------------------------------------------------------------------ views
// A redraw replaces every button. If it lands between the press and the release of a click, the click arrives on
// nothing and the button looks dead. So while a pointer is down, redraws wait. (Four seconds at most: a release that
// happens outside the window is never reported.)
let pressAt = 0;
const pressing = () => pressAt && Date.now() - pressAt < 4000;
document.addEventListener('pointerdown', () => { pressAt = Date.now(); }, true);
document.addEventListener('click', () => { pressAt = 0; }, true);                 // the click is in: its own redraw may run at once
for (const ev of ['pointerup', 'pointercancel']) document.addEventListener(ev, () => setTimeout(() => { pressAt = 0; }, 80), true);
window.addEventListener('blur', () => { pressAt = 0; });
function render() {
  if (pressing()) { clearTimeout(render.wait); render.wait = setTimeout(render, 100); return; }
  const keep = document.activeElement && document.activeElement.dataset?.keep;   // never re-render under someone typing
  if (keep && view.contains(document.activeElement)) return renderConsole();
  const key = S.page + '/' + (S.project?.id || '') + '/' + (S.page === 'studio' ? S.step : '');
  view.classList.toggle('still', key === render.key);   // pieces rise once per page, not on every state change
  render.key = key;
  const y = window.scrollY;
  view.innerHTML = S.page === 'trends' ? trendsView() : S.page === 'studio' ? studioView() : homeView();
  if (view.classList.contains('still')) window.scrollTo(0, y);
  renderConsole();
}

function homeView() {
  const c = S.composer, gpu = S.status?.gpu;
  const gbWarn = c.style === 'giaybo' ? `<div class="note ${S.status?.comfy?.ok ? 'teal' : ''}">${S.status?.comfy?.ok
    ? `Đã thấy ComfyUI (${esc(S.status.comfy.device)}, ${S.status.comfy.vram_gb} GB).`
    : `Phong cách này cần ComfyUI chạy trên máy có GPU từ 12GB${gpu ? ` (máy này: ${esc(gpu.name)}, ${gpu.vram_gb} GB)` : ''}. Bạn vẫn làm được phim nếu nối tới một máy chủ ComfyUI trong Cài đặt, hoặc tự tải ảnh lên từng cảnh.`}</div>` : '';
  return `<div class="wrap">
  <section class="hero">
    <div>
      <div class="kicker rise">Claude làm đạo diễn · bạn duyệt</div>
      <h1 class="hero-title rise" style="--i:1">Từ một ý tưởng tới<br>một <em>phim giấy</em> biết kể chuyện.</h1>
      <div class="sheet pad composer stack rise" style="--i:2">
        <label class="field"><span>Ý tưởng phim</span>
          <textarea id="idea" data-keep="1" placeholder="Ví dụ: chú rùa giấy thi chạy với thỏ, nhưng lần này thỏ mải quay TikTok…">${esc(c.idea)}</textarea></label>
        <div><span class="label">Phong cách (theo hướng dẫn)</span>
          <div class="styles">${Object.entries(STYLES).map(([k, s]) => `<button class="style-card ${c.style === k ? 'on' : ''}" data-act="style" data-v="${k}">
            <div class="art ${s.art}"></div><h3>${s.name}</h3><p class="tiny muted">${s.line}</p></button>`).join('')}</div></div>
        ${gbWarn}
        <div class="row">
          <div class="grow"><span class="label">Khung hình</span><div class="chips">${Object.entries(FORMATS).map(([k, n]) => `<button class="chip ${c.format === k ? 'on' : ''}" data-act="format" data-v="${k}">${n}</button>`).join('')}</div></div>
          <div><span class="label">Thời lượng</span><div class="chips">${DURATIONS.map(([d, n]) => `<button class="chip ${c.duration === d ? 'on' : ''}" data-act="duration" data-v="${d}">${n}</button>`).join('')}</div></div>
        </div>
        <div><span class="label">Giọng kể của câu chuyện</span><div class="chips">${TONES.map(([k, n]) => `<button class="chip ${c.tone === k ? 'on' : ''}" data-act="tone" data-v="${k}">${n}</button>`).join('')}</div>
          ${c.duration >= 90 ? `<p class="tiny muted" style="margin-top:8px">Phim từ 1 phút rưỡi: đạo diễn lập dàn ý cốt truyện trước rồi mới viết phân cảnh${c.style === 'papercraft' ? ', và cảnh giấy được dựng làm nhiều đợt (mỗi đợt 15–40 phút)' : ''}.</p>` : ''}</div>
        <div class="row between">
          <button class="btn" data-act="ideas">${S.busy.ideas ? '<span class="spin"></span>Đang nghĩ…' : 'Gợi ý ý tưởng cho tôi'}</button>
          <button class="btn primary" data-act="create">${S.busy.create ? '<span class="spin"></span>Đang tạo…' : 'Bắt đầu làm phim →'}</button>
        </div>
      </div>
    </div>
    <aside class="sheet kraft pad rise" style="--i:3">
      <div class="aside-title"><h3>Đang hot hôm nay</h3><a class="tiny" href="#/trends">Xem tất cả →</a></div>
      <p class="tiny muted" style="margin-bottom:8px">Bấm một xu hướng để đạo diễn biến nó thành ý tưởng phim.</p>
      <div class="trend-mini">${S.trends.items === null ? '<p class="muted"><span class="spin"></span> Đang tải xu hướng…</p>'
        : S.trends.items.length ? S.trends.items.slice(0, 9).map((t, i) => `<button data-act="trend-idea" data-t="${esc(t.title)}"><span class="n">${String(i + 1).padStart(2, '0')}</span><span class="t">${esc(t.title)}</span><span class="tiny muted">${esc(t.metric)}</span></button>`).join('')
        : `<p class="muted">${esc(S.trends.error || 'Chưa có dữ liệu.')}</p>`}</div>
    </aside>
  </section>
  ${S.ideas ? `<div class="section-h"><div><h2>Ý tưởng gợi ý</h2><p class="muted tiny">${S.ideas.by === 'manual' ? 'Gợi ý theo mẫu có sẵn' + (S.ideas.warning ? ' (đạo diễn chưa trả lời: ' + esc(S.ideas.warning) + ')' : '') : 'Do đạo diễn đề xuất'}${S.ideas.topic ? ' · bám xu hướng «' + esc(S.ideas.topic) + '»' : ''}. Bấm để dùng.</p></div></div>
    <div class="ideas">${S.ideas.ideas.map((x, i) => `<button class="sheet idea rise" style="--i:${i}" data-act="use-idea" data-i="${i}"><h3>${esc(x.title)}</h3><p class="hook">“${esc(x.hook)}”</p><p class="tiny">${esc(x.logline)}</p><p class="tiny muted" style="margin-top:6px">${esc(x.why)}</p></button>`).join('')}</div>` : ''}
  <div class="section-h"><h2>Phim của tôi</h2><span class="muted tiny">${S.projects.length} dự án</span></div>
  ${S.projects.length ? `<div class="grid">${S.projects.map((p, i) => `<a class="sheet film rise" style="--i:${Math.min(i, 8)}" href="#/p/${p.id}">
      <div class="thumb" ${p.thumb ? `style="background-image:url('${p.thumb}')"` : ''}>${p.thumb ? '' : 'Chưa có hình'}</div>
      <div class="meta"><span class="tag ${p.style === 'giaybo' ? 'teal' : ''}">${STYLES[p.style].name}</span>${p.final ? ' <span class="tag plain">Đã xuất</span>' : ''}
        <h3>${esc(p.title)}</h3><p class="tiny muted">${p.scenes} cảnh${p.dur ? ' · ' + fmtT(p.dur) : ''} · ${FORMATS[p.format]} · ${ago(p.updated)}</p></div></a>`).join('')}</div>`
    : '<div class="empty">Chưa có phim nào. Viết một ý tưởng ở trên, hoặc bấm một xu hướng bên phải để bắt đầu.</div>'}
  </div>`;
}

function trendsView() {
  const t = S.trends, src = S.sources;
  return `<div class="wrap">
    <div class="kicker">Nguồn miễn phí, cập nhật trong ngày</div>
    <h1 class="hero-title" style="font-size:clamp(30px,4.4vw,54px)">Bắt <em>trend</em> để chọn đề tài</h1>
    <div class="row between">
      <div class="tabs">${(src?.sources || []).map((s) => `<button class="chip ${t.source === s.id ? 'on' : ''}" data-act="trend-src" data-v="${s.id}" title="${esc(s.hint)}">${esc(s.name)}</button>`).join('')}</div>
      <div class="row"><span class="label" style="margin:0">Quốc gia</span><select id="geo" style="width:auto">${(src?.geos || []).map((g) => `<option value="${g.id}" ${t.geo === g.id ? 'selected' : ''}>${esc(g.name)}</option>`).join('')}</select>
        <button class="btn small" data-act="trend-reload">Tải lại</button></div>
    </div>
    ${t.items === null ? '<p class="muted" style="margin-top:24px"><span class="spin"></span> Đang tải…</p>'
      : t.error ? `<div class="note red" style="margin-top:18px">${esc(t.error)}</div>`
      : `<div class="trend-list">${t.items.map((x, i) => `<article class="sheet trend rise" style="--i:${Math.min(i, 10)}">
          ${x.image ? `<img src="${esc(x.image)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : `<div class="rank">${i + 1}</div>`}
          <div><h3>${esc(x.title)}</h3><p class="tiny"><b>${esc(x.metric)}</b></p><p class="tiny muted">${esc(x.note)}</p>
            <div class="actions"><button class="btn small primary" data-act="trend-idea" data-t="${esc(x.title)}">Lấy ý tưởng phim</button>
            ${x.url ? `<a class="btn small ghost" href="${esc(x.url)}" target="_blank" rel="noopener">Xem nguồn</a>` : ''}</div></div></article>`).join('')}</div>`}
  </div>`;
}

// ------------------------------------------------------------------ studio
// The server keeps the four steps in step: each says ok, todo (never done) or stale (done, but something it is made
// from has changed since), and sync.todo is what one click on "Làm tự động" would do, in order.
const stepState = (p) => p.sync?.steps || {};
const STALE_WHY = { voice: 'đổi giọng', visual: 'cần cập nhật', edit: 'bản cũ' };
const autoJob = () => Object.values(S.jobs).find((j) => j.kind === 'auto' && S.project && j.project === S.project.id && ['queued', 'running'].includes(j.status));
const STAGE_NAMES = { script: 'viết kịch bản', voice: 'lồng tiếng', build: 'dựng cảnh giấy', render: 'render các cảnh', images: 'vẽ ảnh', motion: 'làm chuyển động', assemble: 'ghép phim' };
function autoBox(p) {
  const a = autoJob(), todo = p.sync?.todo || [];
  if (a) return `<div class="auto"><div class="run"><span class="spin"></span>Đang làm tự động${a.stage ? ': ' + STAGE_NAMES[a.stage] : ''}…</div>
    <button class="btn small danger" data-act="job-cancel" data-id="${a.id}">Dừng</button></div>`;
  if (!todo.length) return '<div class="auto"><span class="ok">✓ Bốn bước đã khớp nhau, phim là bản mới nhất.</span></div>';
  return `<div class="auto"><button class="btn primary" data-act="auto">▶ Làm tự động đến hết</button>
    <ol>${todo.map((t) => `<li>${esc(t)}</li>`).join('')}</ol></div>`;
}
function studioView() {
  const p = S.project;
  if (!p) return '<div class="wrap"><p class="muted"><span class="spin"></span> Đang mở dự án…</p></div>';
  const st = stepState(p);
  const body = { script: scriptStep, voice: voiceStep, visual: visualStep, edit: editStep }[S.step](p);
  return `<div class="wrap"><div class="studio">
    <aside class="sheet rail">
      <span class="tag ${p.style === 'giaybo' ? 'teal' : ''}">${STYLES[p.style].name}</span> <span class="tag plain">${FORMATS[p.format]}</span>
      <div class="title">${esc(p.title)}</div>
      <p class="tiny muted">${p.scenes.length} cảnh · dài khoảng <span class="mono">${fmtT(p.total)}</span></p>
      <ol class="steps">${STEPS.map(([k, n]) => `<li><a href="#/p/${p.id}/${k}" class="${S.step === k ? 'on' : ''} ${st[k] === 'ok' ? 'done' : st[k] === 'stale' ? 'stale' : ''}"><span>${n}</span>${st[k] === 'stale' ? `<span class="state">${STALE_WHY[k] || ''}</span>` : ''}</a></li>`).join('')}</ol>
      ${autoBox(p)}
      <hr style="border:0;border-top:1.5px dashed rgba(122,72,22,.4);margin:14px 0">
      <button class="btn small ghost danger" data-act="delete-project">Xoá dự án</button>
    </aside>
    <section>${body}<div id="console"></div></section>
  </div></div>`;
}

function scriptStep(p) {
  const sc = p.script, gb = p.style === 'giaybo', writing = S.busy.script;
  const slow = p.duration >= 50 ? ' (lập dàn ý rồi viết, mất 2–4 phút)' : '';
  const head = `<div class="step-head"><div><h2>Kịch bản và phân cảnh</h2><p>Mỗi cảnh ghi rõ người xem thấy gì, lời kể đọc lên là gì. Sửa trực tiếp, mọi thay đổi tự lưu.</p></div>
    <div class="row"><button class="btn ${p.scenes.length ? '' : 'primary'}" data-act="write-script" ${writing ? 'disabled' : ''}>${writing ? '<span class="spin"></span>Đạo diễn đang viết…' + slow : p.scenes.length ? 'Viết lại kịch bản' : 'Đạo diễn viết kịch bản'}</button>
    ${p.scenes.length ? `<a class="btn primary" href="#/p/${p.id}/voice">Tiếp: lồng tiếng →</a>` : ''}</div></div>`;
  const ideaBox = `<div class="sheet pad stack rise"><label class="field"><span>Ý tưởng</span><textarea data-keep="1" data-bind="idea">${esc(p.idea)}</textarea></label>
    <div class="row" style="align-items:flex-start">
      <div class="grow"><span class="label">Thời lượng mong muốn</span><div class="chips">${DURATIONS.map(([d, n]) => `<button class="chip ${p.duration === d ? 'on' : ''}" data-act="p-duration" data-v="${d}">${n}</button>`).join('')}</div></div>
      <div class="grow"><span class="label">Giọng kể</span><div class="chips">${TONES.map(([k, n]) => `<button class="chip ${(p.tone || 'sausac') === k ? 'on' : ''}" data-act="p-tone" data-v="${k}">${n}</button>`).join('')}</div></div></div>
    <p class="tiny muted">Kịch bản ${fmtT(p.duration)} cần khoảng ${p.plan.scenes} cảnh và ${p.plan.words} từ lời kể.${p.scenes.length ? ` Hiện có ${p.scenes.length} cảnh, ${p.plan.have} từ, đọc lên dài khoảng ${fmtT(p.total)}. Đổi thời lượng hay giọng kể rồi bấm "Viết lại kịch bản" để áp dụng.` : ''}</p>
    <label class="field"><span>Dặn thêm cho đạo diễn (không bắt buộc)</span><input type="text" id="scriptNote" data-keep="1" data-note="script" value="${esc(note('script'))}" placeholder="Ví dụ: nhân vật chính là một chú mèo già, kết mở, có một câu thoại đáng nhớ"></label>
    ${p.scenes.length ? '' : `<div class="row"><span class="muted tiny">Không muốn dùng AI?</span><button class="btn small" data-act="blank-script">Tự viết từ trang trắng</button></div>`}</div>`;
  if (!sc) return head + ideaBox;
  const meta = `<div class="sheet pad stack rise" style="--i:1">
    <div class="row between"><label class="field grow"><span>Tên phim</span><input type="text" data-keep="1" data-bind="script.title" value="${esc(sc.title)}"></label>
      ${sc.palette?.length ? `<div><span class="label">Bảng màu</span><div class="swatches">${sc.palette.map((c, k) => `<i style="background:${esc(c)};--k:${k}" title="${esc(c)}"></i>`).join('')}</div></div>` : ''}</div>
    ${sc.logline ? `<p class="logline">${esc(sc.logline)}</p>` : ''}
    <label class="field"><span>Thông điệp (hiện ra qua hành động, không nói thẳng)</span><input type="text" data-keep="1" data-bind="script.theme" value="${esc(sc.theme || '')}"></label>
    <label class="field"><span>Thế giới (bối cảnh chung)</span><textarea data-keep="1" data-bind="script.world">${esc(sc.world)}</textarea></label>
    ${(sc.characters || []).length ? `<div><span class="label">Hồ sơ nhân vật (giữ cố định để các cảnh nhất quán)</span><div class="stack">${sc.characters.map((c, i) => `<div class="row"><input type="text" style="width:160px" data-keep="1" data-char="${i}" data-k="name" value="${esc(c.name)}"><input type="text" class="grow" data-keep="1" data-char="${i}" data-k="look" value="${esc(c.look)}"></div>`).join('')}</div></div>` : ''}
  </div>`;
  const scenes = p.scenes.map((s, i) => `<article class="sheet scene rise" style="--i:${Math.min(i + 2, 9)}" data-sid="${s.id}">
    <div class="num"><span>${i + 1}</span><button data-act="scene-up" data-i="${i}" title="Đưa lên" aria-label="Đưa cảnh lên">↑</button><button data-act="scene-down" data-i="${i}" title="Đưa xuống" aria-label="Đưa cảnh xuống">↓</button><button data-act="scene-del" data-i="${i}" title="Xoá cảnh" aria-label="Xoá cảnh">✕</button>
      <span class="mono tiny muted">${s.t ? s.t.dur.toFixed(1) + 's' : ''}</span></div>
    <div class="body">
      <label class="field full beat"><span>Nhịp truyện</span><input type="text" data-keep="1" data-scene="${i}" data-k="beat" value="${esc(s.beat || '')}" placeholder="Nhịp truyện, ví dụ: Mở đầu, Biến cố, Lựa chọn, Cao trào, Kết" aria-label="Nhịp truyện của cảnh ${i + 1}"></label>
      <label class="field"><span>Người xem thấy gì</span><textarea data-keep="1" data-scene="${i}" data-k="visual">${esc(s.visual)}</textarea></label>
      <label class="field"><span>Lời kể (sẽ đọc lên và làm phụ đề)</span><textarea data-keep="1" data-scene="${i}" data-k="narration">${esc(s.narration)}</textarea></label>
      ${i === 0 ? hooksBox(p) : ''}
      <label class="field full"><span>Chuyển động, máy quay</span><input type="text" data-keep="1" data-scene="${i}" data-k="motion" value="${esc(s.motion)}"></label>
      ${gb ? `<label class="field"><span>Prompt ảnh cho FLUX (tiếng Anh)</span><textarea data-keep="1" data-scene="${i}" data-k="image_prompt">${esc(s.image_prompt || '')}</textarea></label>
      <label class="field"><span>Prompt chuyển động cho Wan2.2</span><textarea data-keep="1" data-scene="${i}" data-k="motion_prompt">${esc(s.motion_prompt || '')}</textarea></label>` : ''}
    </div></article>`).join('');
  return head + `<div class="stack">${ideaBox}${meta}${scenes}
    <div class="row between"><button class="btn" data-act="scene-add">+ Thêm cảnh</button>${sc.caption ? `<span class="tiny muted" style="max-width:60ch">Mô tả khi đăng: ${esc(sc.caption)}</span>` : ''}</div></div>`;
}

// The director drafts five opening lines and uses one; the others stay one click away.
const firstSentence = (t) => (t.match(/^\s*[“"]?.*?[.!?…]+[”"]?(?=\s|$)/s) || [t])[0];
function hooksBox(p) {
  const hs = p.hooks || [];
  if (!hs.length) return '';
  const cur = (p.scenes[0]?.narration || '').trim();
  return `<div class="field full hooks"><span>Câu mở phim: đạo diễn đã viết ${hs.length} câu, bấm để đổi câu mở của cảnh 1</span>
    <div class="hook-list">${hs.map((h, k) => { const on = cur.startsWith(h.text); return `<button class="hook-opt ${on ? 'on' : ''}" data-act="hook-pick" data-i="${k}" ${on ? 'aria-pressed="true"' : ''}>
      <b>${esc(h.text)}</b><span class="tiny">${on ? 'Đang dùng · ' : ''}${h.words} từ${h.notes.length ? ' · ' + esc(h.notes.join('; ')) : ''}</span></button>`; }).join('')}</div></div>`;
}

function lintHtml(post) {
  if (!post || !post.title) return '<p class="tiny muted">Gõ tiêu đề, hoặc bấm nút bên trên để đạo diễn gợi ý. Bộ soát chỉ là quy tắc kinh nghiệm để bạn xem lại, không đoán được lượt xem.</p>';
  return `<div class="lint"><div class="lint-score ${post.score >= 80 ? 'ok' : post.score >= 60 ? 'mid' : 'no'}"><b>${post.score}</b><span>/100</span></div>
    <ul>${post.issues.map(([, m]) => `<li class="no">${esc(m)}</li>`).join('')}${post.good.map((m) => `<li class="ok">${esc(m)}</li>`).join('')}</ul></div>`;
}
function postPack(p) {
  const sc = p.script || {}, busyP = S.busy.package, opts = sc.post_options || [];
  const scene = sc.post_scene ? p.scenes.findIndex((s) => s.id === sc.post_scene) + 1 : 0;
  return `<div class="sheet pad stack rise" style="--i:2" id="postPack"><div class="row between"><h3>Gói đăng bài</h3>
      <button class="btn small ${sc.post_title ? '' : 'teal'}" data-act="package" ${busyP ? 'disabled' : ''}>${busyP ? '<span class="spin"></span>Đạo diễn đang nghĩ…' : sc.post_title ? 'Gợi ý lại' : 'Đạo diễn gợi ý tiêu đề và ảnh bìa'}</button></div>
    <p class="tiny muted">Tiêu đề và chữ trên ảnh bìa là một cặp: ảnh bìa nói điều tiêu đề chưa nói.</p>
    <label class="field"><span>Tiêu đề khi đăng</span><input type="text" data-keep="1" data-bind="script.post_title" maxlength="140" value="${esc(sc.post_title || '')}" placeholder="Ví dụ: Máy quét từ chối bác Nâu 3 lần"></label>
    <label class="field"><span>Chữ trên ảnh bìa (tối đa 3 từ)</span><input type="text" data-keep="1" data-bind="script.post_thumb" maxlength="60" value="${esc(sc.post_thumb || '')}" placeholder="Ví dụ: BÀN TAY BỐ"></label>
    <div id="postLint">${lintHtml(p.post)}</div>
    ${scene ? `<p class="tiny muted">Khung hình hợp làm ảnh bìa: cảnh ${scene}.</p>` : ''}
    ${opts.length > 1 ? `<div><span class="label">Các cặp khác đạo diễn đề xuất</span><div class="hook-list">${opts.map((o, k) => `<button class="hook-opt ${o.title === sc.post_title ? 'on' : ''}" data-act="post-pick" data-i="${k}"><b>${esc(o.title)}</b><span class="tiny">Ảnh bìa: ${esc(o.thumb || 'chưa có')} · ${o.score}/100</span></button>`).join('')}</div></div>` : ''}
    ${sc.caption ? `<label class="field"><span>Mô tả gợi ý khi đăng</span><textarea readonly onclick="this.select()">${esc(sc.caption)}</textarea></label>` : ''}</div>`;
}

function voiceStep(p) {
  const voices = S.voices || [], run = jobRunning('voice');
  const redo = new Set([...(p.sync?.voice?.missing || []), ...(p.sync?.voice?.stale || [])]);
  const stale = redo.size || p.scenes.filter((s) => !s.audio && s.narration).length;
  return `<div class="step-head"><div><h2>Lồng tiếng Việt</h2><p>VieNeu-TTS đọc lời kể ngay trên máy (CPU). Độ dài mỗi cảnh sẽ lấy theo đúng độ dài câu đọc, nên hãy lồng tiếng trước khi tạo hình.</p></div>
    <div class="row"><button class="btn ${stale ? 'primary' : ''}" data-act="voice-all" ${run || !p.scenes.length ? 'disabled' : ''}>${run ? '<span class="spin"></span>Đang đọc…' : stale === p.scenes.length ? 'Lồng tiếng tất cả' : stale ? `Lồng tiếng ${stale} cảnh còn thiếu hoặc đã đổi` : 'Đọc lại tất cả'}</button>
    ${!stale && p.scenes.length ? `<a class="btn primary" href="#/p/${p.id}/visual">Tiếp: tạo hình →</a>` : ''}</div></div>
  <div class="stack">
    ${p.sync?.voice?.stale?.length ? `<div class="note sync"><span>Bạn đã đổi giọng đọc: ${p.sync.voice.stale.length} cảnh vẫn là giọng cũ. Bấm nút lồng tiếng để đọc lại bằng giọng mới.</span></div>` : ''}
    <div class="sheet pad rise"><span class="label">Giọng đọc (bấm ▶ để nghe thử; lần đầu sẽ tải mô hình về máy)</span>
      <div class="voice-grid">${voices.length ? voices.map((v) => `<span class="voice ${(p.voice || '') === v.id ? 'on' : ''}"><button data-act="voice-pick" data-v="${esc(v.id)}" title="${esc(v.label)}">${voiceLabel(v)}</button><button class="play" data-act="voice-play" data-v="${esc(v.id)}" data-src="${esc(v.preview || '')}" title="Nghe thử" aria-label="Nghe thử giọng ${esc(v.label)}">▶</button></span>`).join('') : '<span class="muted">Đang tải danh sách giọng…</span>'}</div>
      ${p.voice ? '' : '<p class="tiny muted" style="margin-top:8px">Chưa chọn giọng: sẽ dùng giọng mặc định của VieNeu-TTS.</p>'}</div>
    ${p.scenes.length ? `<div class="sheet rise" style="--i:1">${p.scenes.map((s, i) => `<div class="take" style="${i ? 'border-top:1.5px dashed rgba(122,72,22,.35)' : ''}">
        <div class="n">${i + 1}</div><div><p>${esc(s.narration) || '<span class="muted">Cảnh không lời (dài khoảng 3 giây)</span>'}</p></div>
        <div>${s.audio ? `<audio controls preload="none" src="${p.base}${s.audio.file}"></audio><div class="row between tiny muted"><span class="mono">${s.audio.dur.toFixed(1)} giây · ${esc(s.audio.voice || 'giọng mặc định')}</span><button class="btn small ghost" data-act="voice-one" data-v="${s.id}" ${run ? 'disabled' : ''}>Đọc lại</button></div>`
          : `<button class="btn small" data-act="voice-one" data-v="${s.id}" ${run || !s.narration ? 'disabled' : ''}>Đọc cảnh này</button>`}</div></div>`).join('')}</div>`
      : '<div class="empty">Chưa có kịch bản. Quay lại bước Kịch bản trước.</div>'}
  </div>`;
}

// VieNeu labels read "⭐ Hải Đăng — Nam · Bắc · Phong cách tự nhiên": show the name, then who and how.
function voiceLabel(v) {
  const [name, meta = ''] = v.label.split(' — ');
  return `<b>${esc(name.trim())}</b><small>${esc(meta.replace(/Phong cách |Giọng /g, '').trim())}</small>`;
}
// The director reports in light Markdown: paragraphs, "- " bullets, **bold**, `code`. Nothing else is interpreted.
function md(text) {
  const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
  let out = '', list = false;
  for (const raw of String(text).split(/\n/)) {
    const line = raw.trim(), li = /^[-*•]\s+/.test(line);
    if (list && !li) { out += '</ul>'; list = false; }
    if (!line) continue;
    if (li) { if (!list) { out += '<ul>'; list = true; } out += `<li>${inline(line.replace(/^[-*•]\s+/, ''))}</li>`; }
    else out += `<p>${inline(line.replace(/^#+\s*/, ''))}</p>`;
  }
  return out + (list ? '</ul>' : '');
}
const frameClass = (p) => (p.format === '1080p' ? 'phone wide' : p.format === 'square' ? 'phone sq' : 'phone');
const arOf = (p) => (p.format === '1080p' ? '16 / 9' : p.format === 'square' ? '1' : '9 / 16');

function visualStep(p) {
  if (!p.scenes.length) return '<div class="step-head"><h2>Tạo hình</h2></div><div class="empty">Chưa có kịch bản.</div>';
  const noVoice = p.scenes.some((s) => !s.audio && s.narration);
  const warn = noVoice ? '<div class="note">Một số cảnh chưa lồng tiếng. Nên lồng tiếng trước: độ dài mỗi cảnh được dựng theo độ dài lời kể.</div>' : '';
  return p.style === 'papercraft' ? paperStep(p, warn) : giayboStep(p, warn);
}

// What changed in the script since the paper world was built, scene by scene ("cảnh 3, 5"), with one button to catch up.
function syncNote(p) {
  const v = p.sync?.visual || {}, num = (id) => p.scenes.findIndex((s) => s.id === id) + 1;
  if (!v.update) return v.render && (p.paper?.rendered || p.scenes.some((s) => s.clip)) && !jobRunning('render') ? '<div class="note sync"><span>Clip đang theo bản dựng hoặc thời lượng cũ. Bấm "Render lại các cảnh" để có clip mới.</span></div>' : '';
  const bits = [];
  if (v.changed?.length) bits.push(`đổi nội dung cảnh ${v.changed.map(num).join(', ')}`);
  if (v.added?.length) bits.push(`thêm cảnh ${v.added.map(num).join(', ')}`);
  if (v.removed?.length) bits.push(`xoá ${v.removed.length} cảnh`);
  if (v.moved?.length) bits.push(`đổi thời lượng cảnh ${v.moved.map(num).join(', ')}`);
  if (v.world) bits.push('đổi bối cảnh hoặc nhân vật');
  return `<div class="note sync"><span><b>Kịch bản đã đổi sau lần dựng:</b> ${bits.join('; ')}. Cảnh giấy chưa theo kịch bản mới. Yêu cầu chỉnh sửa bạn gửi bên dưới cũng sẽ mang theo các thay đổi này.</span>
    <button class="btn small teal" data-act="paper-sync" ${jobRunning('build') ? 'disabled' : ''}>Cập nhật cảnh giấy theo kịch bản</button></div>`;
}
function paperStep(p, warn) {
  const building = jobRunning('build'), rendering = jobRunning('render'), st = S.status || {};
  const ready = p.paper_ready, clips = p.scenes.filter((s) => s.clip).length;
  const pending = (p.paper?.pending || []).filter((g) => g.length), passes = Math.max(1, Math.ceil(p.scenes.length / 4));
  const many = p.scenes.length > 6;
  const need = !S.status ? [] : [!st.claude && 'Claude Code', !st.papercraft && 'skill papercraft', !st.playwright && 'Playwright', !st.chrome && 'Chrome'].filter(Boolean);
  return `<div class="step-head"><div><h2>Dựng cảnh giấy pop-up</h2><p>Claude Code đọc skill papercraft rồi tự viết cả thế giới giấy cho phim này: nhân vật, bối cảnh, máy quay cho từng cảnh. Bạn xem trước, yêu cầu chỉnh, rồi render ra clip.</p></div>
    <div class="row">${ready && !pending.length ? `<button class="btn ${clips === p.scenes.length ? '' : 'primary'}" data-act="paper-render" ${rendering || building ? 'disabled' : ''}>${rendering ? '<span class="spin"></span>Đang render…' : clips ? 'Render lại các cảnh' : 'Render các cảnh ra clip'}</button>` : ''}
    ${clips === p.scenes.length ? `<a class="btn primary" href="#/p/${p.id}/edit">Tiếp: ghép phim →</a>` : ''}</div></div>
  <div class="stack">${warn}
    ${need.length ? `<div class="note red">Máy đang thiếu: ${need.join(', ')}. Xem mục Cài đặt để biết cách bổ sung.</div>` : ''}
    ${!ready ? `<div class="sheet pad stack rise"><h3>Chưa có thế giới giấy</h3>
        <p class="muted">Đạo diễn sẽ dựng một thế giới chung cho ${p.scenes.length} cảnh, dài ${fmtT(p.total)}. ${many ? `Phim dài nên được dựng làm ${passes} đợt, mỗi đợt vài cảnh và mất 15–40 phút; tiến độ được lưu sau từng đợt, dừng giữa chừng vẫn dựng tiếp được.` : 'Việc này thường mất 15–40 phút.'} Việc dựng dùng hạn mức Claude của bạn; bạn có thể theo dõi từng bước trong nhật ký bên dưới và bấm Dừng bất cứ lúc nào.</p>
        <label class="field"><span>Dặn thêm về hình ảnh (không bắt buộc)</span><input type="text" id="buildNote" data-keep="1" data-note="build" value="${esc(note('build'))}" placeholder="Ví dụ: tông màu hoàng hôn ấm, nhiều đom đóm"></label>
        <div><button class="btn primary" data-act="paper-build" ${building || need.includes('Claude Code') ? 'disabled' : ''}>${building ? '<span class="spin"></span>Đạo diễn đang dựng…' : 'Dựng thế giới giấy'}</button></div></div>`
    : `<div class="split">
        <div class="stack">
          ${pending.length ? `<div class="note"><b>Mới dựng xong một phần.</b> Còn ${pending.length} đợt (cảnh ${+pending[0][0].slice(1)}–${+pending[pending.length - 1].slice(-1)[0].slice(1)}) chưa dựng. <button class="btn small primary" data-act="paper-continue" ${building ? 'disabled' : ''}>${building ? '<span class="spin"></span>Đang dựng tiếp…' : 'Dựng tiếp các cảnh còn lại'}</button></div>` : ''}
          ${syncNote(p)}
          <div class="sheet pad stack rise"><h3>Báo cáo của đạo diễn</h3><div class="report">${md(p.paper?.report || 'Chưa có báo cáo.')}</div></div>
          <div class="sheet pad stack rise" style="--i:1"><h3>Yêu cầu chỉnh sửa</h3>
            <textarea id="buildNote" data-keep="1" data-note="build" placeholder="Ví dụ: cảnh 2 cho thỏ to hơn và đứng giữa khung; thêm lá rơi ở cảnh cuối">${esc(note('build'))}</textarea>
            <div class="row"><button class="btn teal" data-act="paper-revise" ${building ? 'disabled' : ''}>${building ? '<span class="spin"></span>Đang sửa…' : 'Gửi cho đạo diễn sửa'}</button>
            <button class="btn ghost small" data-act="paper-rebuild" ${building ? 'disabled' : ''}>Dựng lại từ đầu</button></div></div>
          <div><span class="label">Clip từng cảnh</span><div class="clips" style="--ar:${arOf(p)}">${p.scenes.map((s, i) => `<div class="sheet clip">${s.clip ? `<video src="${p.base}${s.clip}?v=${s.clip_v || 0}" muted loop playsinline preload="metadata" onmouseenter="this.play()" onmouseleave="this.pause()"></video>` : `<div class="ph">Chưa render</div>`}
            <div class="cap"><b>Cảnh ${i + 1}</b><span class="mono muted">${s.t.dur.toFixed(1)}s</span></div></div>`).join('')}</div></div>
        </div>
        <div class="stack"><span class="label">Xem trước trực tiếp (cảnh giấy thật, chạy trong trình duyệt)</span>
          <div class="${frameClass(p)}"><iframe title="Xem trước cảnh giấy" src="${p.base}paper/index.html?v=${p.paper?.built || 0}"></iframe></div>
          <div class="row"><button class="btn small" data-act="paper-replay">↺ Chiếu lại từ đầu</button>
          <a class="btn small ghost" href="${p.base}paper/index.html" target="_blank" rel="noopener">Mở cửa sổ riêng</a></div>
          <p class="tiny muted">Cảnh giấy cần vài giây để dựng rồi tự chiếu một lượt (chưa có tiếng).</p></div>
      </div>`}
  </div>`;
}

function giayboStep(p, warn) {
  const cf = S.status?.comfy || {}, drawing = jobRunning('images'), moving = jobRunning('motion');
  const imgs = p.scenes.filter((s) => s.image).length, clips = p.scenes.filter((s) => s.clip).length;
  return `<div class="step-head"><div><h2>Vẽ ảnh giấy bồi và làm chuyển động</h2><p>FLUX + LoRA giấy vẽ từng cảnh (cùng seed <span class="mono">${p.seed}</span> và cùng hồ sơ nhân vật để giữ nhất quán), rồi Wan2.2 biến ảnh thành clip. Cả hai chạy trên ComfyUI.</p></div>
    <div class="row">${clips === p.scenes.length ? `<a class="btn primary" href="#/p/${p.id}/edit">Tiếp: ghép phim →</a>` : ''}</div></div>
  <div class="stack">${warn}
    <div class="note ${cf.ok ? 'teal' : 'red'}">${cf.ok ? `ComfyUI đang chạy tại <span class="mono">${esc(cf.url)}</span> (${esc(cf.device)}, ${cf.vram_gb} GB VRAM)${cf.enough ? '.' : '. VRAM dưới 12GB: FLUX.1-dev và Wan2.2 có thể không chạy nổi.'}`
      : `Chưa kết nối được ComfyUI tại <span class="mono">${esc(cf.url || '')}</span>. Mở ComfyUI trên máy có GPU từ 12GB rồi nhập địa chỉ trong Cài đặt. Trong lúc đó bạn vẫn có thể tải ảnh của riêng mình lên từng cảnh và dùng "Chuyển động nhẹ".`}</div>
    <div class="sheet pad row rise">
      <button class="btn ${imgs < p.scenes.length ? 'primary' : ''}" data-act="gb-images" ${drawing || !cf.ok ? 'disabled' : ''}>${drawing ? '<span class="spin"></span>Đang vẽ…' : imgs ? 'Vẽ lại tất cả bằng FLUX' : 'Vẽ tất cả bằng FLUX'}</button>
      <button class="btn ${imgs && clips < p.scenes.length ? 'primary' : ''}" data-act="gb-wan" ${moving || !cf.ok || !imgs ? 'disabled' : ''}>${moving ? '<span class="spin"></span>Đang làm…' : 'Làm chuyển động bằng Wan2.2'}</button>
      <button class="btn" data-act="gb-kb" ${moving || !imgs ? 'disabled' : ''}>Chuyển động nhẹ (không cần GPU)</button>
      <span class="tiny muted">${imgs}/${p.scenes.length} ảnh · ${clips}/${p.scenes.length} clip</span>
    </div>
    <div class="clips" style="--ar:${arOf(p)};grid-template-columns:repeat(auto-fill,minmax(190px,1fr))">${p.scenes.map((s, i) => `<div class="sheet clip rise" style="--i:${Math.min(i, 8)}">
      ${s.clip ? `<video src="${p.base}${s.clip}?v=${s.clip_v || 0}" muted loop playsinline preload="metadata" poster="${s.image ? p.base + s.image : ''}" onmouseenter="this.play()" onmouseleave="this.pause()"></video>`
        : s.image ? `<img src="${p.base}${s.image}" alt="Ảnh cảnh ${i + 1}">` : `<div class="ph">${esc(s.visual).slice(0, 90) || 'Chưa có ảnh'}</div>`}
      <div class="cap"><b>Cảnh ${i + 1}</b><label class="btn small ghost" style="cursor:pointer">Tải ảnh lên<input type="file" accept="image/*" hidden data-upload="${s.id}"></label></div></div>`).join('')}</div>
  </div>`;
}

function editStep(p) {
  const run = jobRunning('assemble'), a = p.scenes.filter((s) => s.audio || !s.narration).length, c = p.scenes.filter((s) => s.clip).length, n = p.scenes.length;
  const ok = n > 0 && a === n && c === n, f = p.final;
  const both = f && f.sub && f.clean, showSub = both ? S.subOn : !!(f && f.subtitles);
  const src = f ? p.base + (both ? (S.subOn ? f.sub : f.clean) : f.file) : '';
  const size = f?.sub_size || 'medium';
  return `<div class="step-head"><div><h2>Ghép hình, tiếng và phụ đề</h2><p>ffmpeg khớp từng clip với lời kể, cân âm lượng về −14 LUFS và xuất MP4 sẵn sàng đăng: một bản có phụ đề tiếng Việt, một bản không, để bạn bật tắt tuỳ ý.</p></div></div>
  <div class="split">
    <div class="stack">
      <div class="sheet pad stack rise"><div class="checks">
        <div class="check ${n ? 'ok' : 'no'}"><i>${n ? '✓' : '!'}</i>Kịch bản: ${n} cảnh</div>
        <div class="check ${a === n && n ? 'ok' : 'no'}"><i>${a === n && n ? '✓' : '!'}</i>Lồng tiếng: ${a}/${n} cảnh</div>
        <div class="check ${c === n && n ? 'ok' : 'no'}"><i>${c === n && n ? '✓' : '!'}</i>Hình: ${c}/${n} clip</div></div>
        ${f && p.sync?.edit?.stale ? `<div class="note sync"><span><b>Phim đang là bản cũ:</b> ${ok ? 'hình hoặc tiếng đã đổi sau lần ghép. Bấm "Ghép lại" để có bản mới.' : 'có bước trước chưa xong. Bấm "Làm tự động đến hết" ở cột trái để làm nốt rồi ghép lại luôn.'}</span></div>` : ''}
        <div class="row"><label class="row" style="cursor:pointer;gap:8px"><input type="checkbox" id="subs" checked style="width:18px;height:18px"> <b>Xuất kèm bản có phụ đề</b></label>
          <label class="row" style="gap:8px"><span class="muted tiny">Cỡ chữ</span><select id="subSize" style="width:auto">${[['small', 'Nhỏ'], ['medium', 'Vừa'], ['large', 'Lớn']].map(([k, t]) => `<option value="${k}" ${size === k ? 'selected' : ''}>${t}</option>`).join('')}</select></label></div>
        <p class="tiny muted">Phụ đề khớp theo từng câu của giọng đọc, chữ Be Vietnam Pro, đặt trong vùng an toàn của TikTok/Reels/Shorts.</p>
        <div class="row"><span class="label" style="margin:0">Nhạc nền (không bắt buộc)</span>
          ${p.music ? `<span class="tag plain">${esc(p.music.split('/').pop())}</span><button class="btn small ghost danger" data-act="music-del">Bỏ nhạc</button>` : `<label class="btn small" style="cursor:pointer">Chọn file nhạc<input type="file" accept="audio/*" hidden data-music="1"></label>`}</div>
        <p class="tiny muted">Chỉ dùng nhạc bạn có quyền sử dụng (tự làm, CC BY có ghi công, hoặc đã mua bản quyền). Muốn dùng âm thanh đang hot thì xuất phim rồi thêm nhạc ngay trong app TikTok/Reels/Shorts.</p>
        <div><button class="btn primary" data-act="assemble" ${run || !ok ? 'disabled' : ''}>${run ? '<span class="spin"></span>Đang ghép…' : f ? 'Ghép lại' : 'Ghép phim'}</button></div>
      </div>
      ${f ? `<div class="sheet pad stack rise" style="--i:1"><h3>Phim đã xong</h3>
        <p><span class="mono">${fmtT(f.dur)}</span> · ${f.size_mb} MB · ${FORMATS[p.format]} · xuất ${ago(f.at)}</p>
        <div class="row">${f.sub ? `<a class="btn teal" href="${p.base}${f.sub}" download="${esc(p.title)} (phụ đề).mp4">Tải bản có phụ đề</a>` : ''}
          <a class="btn ${f.sub ? '' : 'teal'}" href="${p.base}${f.clean || f.file}" download="${esc(p.title)}.mp4">Tải bản ${f.sub ? 'không phụ đề' : 'MP4'}</a>
          ${f.srt ? `<a class="btn ghost" href="${p.base}${f.srt}" download="${esc(p.title)}.srt" title="File phụ đề rời, tải lên YouTube/Facebook để người xem tự bật tắt">Tải file .srt</a>` : ''}</div>
        </div>` : ''}
      ${f && p.script ? postPack(p) : ''}
    </div>
    <div class="stack">${f ? `<div class="${frameClass(p)}"><video controls playsinline src="${src}" poster="${p.base}out/poster.jpg?v=${f.at}"></video></div>
        ${both ? `<button class="switch ${showSub ? 'on' : ''}" data-act="sub-toggle" role="switch" aria-checked="${showSub}"><i></i><span>Phụ đề: <b>${showSub ? 'Bật' : 'Tắt'}</b></span></button>` : `<p class="tiny muted" style="text-align:center">${f.subtitles ? 'Bản này có phụ đề. Ghép lại để có thêm bản không phụ đề.' : 'Bản này không có phụ đề.'}</p>`}`
      : `<div class="${frameClass(p)}"><div style="display:grid;place-items:center;color:#6a5136;font-weight:700;text-align:center;padding:20px">Phim sẽ hiện ở đây sau khi ghép</div></div>`}</div>
  </div>`;
}

// ------------------------------------------------------------------ settings drawer
function openSettings() {
  const s = S.settings || {}, st = S.status || {};
  const row = (ok, name, hint) => `<div class="check ${ok ? 'ok' : 'no'}"><i>${ok ? '✓' : '!'}</i><span>${name}${ok ? '' : ` <span class="tiny muted">· ${hint}</span>`}</span></div>`;
  const d = $('#drawer');
  d.hidden = false;
  d.innerHTML = `<div class="panel" role="dialog" aria-label="Cài đặt"><div class="row between"><h2>Cài đặt</h2><button class="btn small ghost" data-act="close-drawer">Đóng ✕</button></div>
    <p class="muted tiny">Mọi thứ lưu trên máy bạn, trong thư mục data/.</p><hr>
    <h3>Công cụ trên máy</h3><div class="checks" style="margin-top:10px">
      ${row(st.ffmpeg, 'ffmpeg (ghép phim)', 'cài bằng: winget install Gyan.FFmpeg')}
      ${row(st.vieneu, 'VieNeu-TTS (lồng tiếng Việt)', 'chạy lại cai-dat.bat')}
      ${row(st.papercraft, 'Skill papercraft', 'thiếu thư mục .claude/skills/papercraft')}
      ${row(st.playwright && st.chrome, 'Playwright + Chrome (render cảnh giấy)', 'cần cài Google Chrome')}
      ${row(st.claude, 'Claude Code (đạo diễn, dựng cảnh giấy)', 'cài Claude Code và đăng nhập')}
      ${row(st.comfy?.ok, 'ComfyUI (chỉ cần cho Giấy bồi vẽ tay)', 'chưa thấy tại ' + esc(st.comfy?.url || ''))}
      <p class="tiny muted">GPU máy này: ${st.gpu ? esc(st.gpu.name) + ', ' + st.gpu.vram_gb + ' GB' : 'không thấy GPU NVIDIA'}. Giấy bồi vẽ tay cần từ 12 GB.</p></div><hr>
    <h3>Đạo diễn (viết ý tưởng và kịch bản)</h3>
    <div class="chips" style="margin:10px 0">${[['claude', 'Claude Code trên máy'], ['api', 'API miễn phí'], ['manual', 'Tự viết']].map(([k, n]) => `<button class="chip ${s.director === k ? 'on' : ''}" data-act="set-director" data-v="${k}">${n}</button>`).join('')}</div>
    <div class="stack">
      <div class="row"><label class="field grow"><span>Mô hình viết kịch bản</span><select data-set="claude_model">${['sonnet', 'opus', 'fable', 'haiku'].map((m) => `<option ${s.claude_model === m ? 'selected' : ''}>${m}</option>`).join('')}</select></label>
        <label class="field grow"><span>Mô hình dựng cảnh giấy</span><select data-set="claude_build_model">${[['', 'Mặc định của Claude Code'], ['sonnet', 'sonnet'], ['opus', 'opus'], ['fable', 'fable']].map(([v, n]) => `<option value="${v}" ${s.claude_build_model === v ? 'selected' : ''}>${n}</option>`).join('')}</select></label></div>
      <label class="field"><span>API miễn phí: địa chỉ (chuẩn OpenAI)</span><input type="url" data-set="api_base" value="${esc(s.api_base)}"></label>
      <div class="chips">${[['Groq', 'https://api.groq.com/openai/v1'], ['Gemini', 'https://generativelanguage.googleapis.com/v1beta/openai'], ['OpenRouter', 'https://openrouter.ai/api/v1']].map(([n, u]) => `<button class="chip" data-act="preset-api" data-v="${u}">${n}</button>`).join('')}</div>
      <label class="field"><span>API key ${s.api_key_set ? '(đã lưu; để trống nếu không đổi)' : ''}</span><input type="password" data-set="api_key" autocomplete="off" placeholder="${s.api_key_set ? '••••••••' : 'dán key của bạn'}"></label>
      <label class="field"><span>Tên mô hình (để trống: tự chọn)</span><input type="text" data-set="api_model" value="${esc(s.api_model)}"></label>
    </div><hr>
    <h3>Giấy bồi vẽ tay</h3><div class="stack" style="margin-top:10px">
      <label class="field"><span>Địa chỉ ComfyUI</span><input type="url" data-set="comfy_url" value="${esc(s.comfy_url)}"></label>
      <label class="field"><span>Từ khoá kích hoạt LoRA giấy</span><input type="text" data-set="lora_trigger" value="${esc(s.lora_trigger)}"></label>
      <p class="tiny muted">Tên file mô hình (FLUX, LoRA, Wan2.2) nằm trong hai file ở thư mục <span class="mono">workflows/</span>; sửa cho khớp với ComfyUI của bạn.</p></div><hr>
    <h3>Xu hướng</h3><div class="stack" style="margin-top:10px">
      <label class="field"><span>YouTube Data API key ${s.youtube_key_set ? '(đã lưu)' : '(không bắt buộc, miễn phí)'}</span><input type="password" data-set="youtube_key" autocomplete="off"></label></div><hr>
    <button class="btn primary" data-act="save-settings">Lưu cài đặt</button></div>`;
}
const closeDrawer = () => { S.drawerToken = 0; $('#drawer').hidden = true; $('#drawer').innerHTML = ''; };
document.addEventListener('input', (e) => { if (e.target.closest?.('#drawer')) $('#drawer').dataset.dirty = '1'; });

// ------------------------------------------------------------------ editing (auto-save)
let saveTimer = null;
function queueSave() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    const p = S.project; if (!p) return;
    try {
      const n = await api('PATCH', `/api/projects/${p.id}`, { idea: p.idea, script: p.script || undefined, scenes: p.scenes.map(({ id, beat, visual, narration, motion, image_prompt, motion_prompt }) => ({ id, beat, visual, narration, motion, image_prompt, motion_prompt })) });
      S.project = n;
      const lint = $('#postLint'); if (lint) lint.innerHTML = lintHtml(n.post);
      if (!document.activeElement?.dataset?.keep) render();
    } catch (e) { fail(e); }
  }, 700);
}
async function flushSave() { if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; const p = S.project; if (p) S.project = await api('PATCH', `/api/projects/${p.id}`, { idea: p.idea, script: p.script || undefined, scenes: p.scenes }); } }
document.addEventListener('input', (e) => {
  const el = e.target, p = S.project;
  if (el.id === 'idea') { S.composer.idea = el.value; saveComposer(); return; }
  if (el.dataset.note) { setNote(el.dataset.note, el.value); return; }
  if (!p) return;
  if (el.dataset.bind === 'idea') p.idea = el.value;
  else if (el.dataset.bind?.startsWith('script.')) p.script[el.dataset.bind.slice(7)] = el.value;
  else if (el.dataset.char !== undefined) p.script.characters[+el.dataset.char][el.dataset.k] = el.value;
  else if (el.dataset.scene !== undefined) p.scenes[+el.dataset.scene][el.dataset.k] = el.value;
  else return;
  queueSave();
});
// Leaving a field lets the page catch up on what changed meanwhile (render() itself waits while a button is held).
document.addEventListener('focusout', (e) => {
  if (e.target.dataset?.keep && S.page === 'studio') setTimeout(() => { if (!document.activeElement?.dataset?.keep && !saveTimer) render(); }, 60);
});
document.addEventListener('change', async (e) => {
  const el = e.target, p = S.project;
  if (el.id === 'geo') { S.trends.geo = el.value; loadTrends(); }
  if (el.dataset.upload && el.files[0] && p) { const fd = new FormData(); fd.append('file', el.files[0]); try { S.project = await api('POST', `/api/projects/${p.id}/scenes/${el.dataset.upload}/image`, fd); render(); toast('Đã nhận ảnh'); } catch (err) { fail(err); } }
  if (el.dataset.music && el.files[0] && p) { const fd = new FormData(); fd.append('file', el.files[0]); try { S.project = await api('POST', `/api/projects/${p.id}/music`, fd); render(); } catch (err) { fail(err); } }
});

// ------------------------------------------------------------------ actions
async function getIdeas(topic) {
  await busy('ideas', async () => {
    const r = await api('POST', '/api/ideas', { topic: topic ?? '', style: S.composer.style, note: topic ? '' : S.composer.idea, duration: S.composer.duration, tone: S.composer.tone });
    S.ideas = { ...r, topic };
  });
  if (S.page !== 'home') location.hash = '#/';
  setTimeout(() => $('.ideas')?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 120);
}
async function setPlan(patch) {
  await flushSave();
  S.project = await api('PATCH', `/api/projects/${S.project.id}`, patch);
  render();
}
async function writeScript() {
  const p = S.project, note = S.notes?.[noteKey('script')] || $('#scriptNote')?.value || '';
  if (p.scenes.length && !confirm('Viết lại sẽ thay toàn bộ kịch bản hiện tại (kể cả tiếng và hình đã làm). Tiếp tục?')) return;
  await flushSave();
  await busy('script', async () => { S.project = await api('POST', `/api/projects/${p.id}/script`, { note }); setNote('script', ''); toast('Kịch bản đã xong, mời bạn duyệt'); });
}
const moveScene = (i, d) => { const a = S.project.scenes, j = i + d; if (j < 0 || j >= a.length) return; [a[i], a[j]] = [a[j], a[i]]; queueSave(); render(); };

const ACT = {
  settings: async () => {
    // open with the saved values; refresh the tool check behind it, but never over what the user is typing and never after they closed it
    const d = $('#drawer'), token = (S.drawerToken = Date.now());
    delete d.dataset.dirty;
    try { if (!S.settings) await loadSettings(); } catch (e) { return fail(e); }
    openSettings();
    loadStatus().then(() => { if (!d.hidden && S.drawerToken === token && !d.dataset.dirty) openSettings(); });
  },
  'close-drawer': closeDrawer,
  style: (el) => { S.composer.style = el.dataset.v; saveComposer(); render(); },
  format: (el) => { S.composer.format = el.dataset.v; saveComposer(); render(); },
  duration: (el) => { S.composer.duration = +el.dataset.v; saveComposer(); render(); },
  tone: (el) => { S.composer.tone = el.dataset.v; saveComposer(); render(); },
  'p-duration': (el) => setPlan({ duration: +el.dataset.v }),
  'p-tone': (el) => setPlan({ tone: el.dataset.v }),
  'sub-toggle': () => { const v = $('.phone video'); const t = v ? v.currentTime : 0, playing = v && !v.paused; S.subOn = !S.subOn; render(); const n = $('.phone video'); if (n) { n.currentTime = t; if (playing) n.play().catch(() => {}); } },
  ideas: () => getIdeas(null),
  'trend-idea': (el) => { toast(`Đang nhờ đạo diễn nghĩ ý tưởng từ «${el.dataset.t}»…`); getIdeas(el.dataset.t); },
  'use-idea': (el) => { const x = S.ideas.ideas[+el.dataset.i]; S.composer.idea = `${x.title}. ${x.logline} Câu mở đầu: “${x.hook}”`; saveComposer(); render(); window.scrollTo({ top: 0, behavior: 'smooth' }); },
  create: () => busy('create', async () => {
    const c = S.composer;
    if (!c.idea.trim()) { toast('Hãy viết một ý tưởng, hoặc bấm "Gợi ý ý tưởng cho tôi".', true); return; }
    const p = await api('POST', '/api/projects', { title: '', idea: c.idea.trim(), style: c.style, format: c.format, duration: c.duration, tone: c.tone });
    S.project = p; S.composer.idea = ''; saveComposer(); S.ideas = null;
    location.hash = `#/p/${p.id}/script`;
    const s = S.settings || await loadSettings();     // settings may still be loading on a fresh page
    if (s.director !== 'manual') setTimeout(writeScript, 250);
  }),
  'trend-src': (el) => { S.trends.source = el.dataset.v; loadTrends(); },
  'trend-reload': loadTrends,
  'write-script': writeScript,
  'hook-pick': (el) => {
    const p = S.project, s = p.scenes[0], h = p.hooks[+el.dataset.i].text, cur = (s.narration || '').trim();
    const old = p.hooks.map((x) => x.text).find((x) => cur.startsWith(x)) ?? firstSentence(cur);
    if (old === h) return;
    s.narration = (h + ' ' + cur.slice(old.length).trim()).trim();
    if (s.audio) toast('Đã đổi câu mở. Cảnh 1 cần lồng tiếng lại.'); else toast('Đã đổi câu mở của cảnh 1');
    queueSave(); render();
  },
  package: () => busy('package', async () => { await flushSave(); S.project = await api('POST', `/api/projects/${S.project.id}/package`); toast('Đã có tiêu đề và chữ ảnh bìa, mời bạn duyệt'); }),
  'post-pick': (el) => { const sc = S.project.script, o = sc.post_options[+el.dataset.i]; sc.post_title = o.title; sc.post_thumb = o.thumb; sc.post_scene = o.scene; queueSave(); render(); },
  'blank-script': async () => { S.project = await api('POST', `/api/projects/${S.project.id}/script/blank`); render(); },
  'scene-add': () => { S.project.scenes.push({ id: null, visual: '', narration: '', motion: '' }); queueSave(); render(); },
  'scene-del': (el) => { if (confirm('Xoá cảnh này?')) { S.project.scenes.splice(+el.dataset.i, 1); queueSave(); render(); } },
  'scene-up': (el) => moveScene(+el.dataset.i, -1),
  'scene-down': (el) => moveScene(+el.dataset.i, 1),
  'voice-pick': async (el) => { const v = S.project.voice === el.dataset.v ? '' : el.dataset.v; S.project = await api('PATCH', `/api/projects/${S.project.id}`, { voice: v }); render(); },
  'voice-play': (el) => { if (el.dataset.src) new Audio(el.dataset.src).play(); else { toast('Đang tạo bản nghe thử (lần đầu hơi lâu)…'); api('POST', '/api/voices/preview', { voice: el.dataset.v }).then(trackJob).catch(fail); } },
  'voice-all': async () => { await flushSave(); const sy = S.project.sync?.voice || {}; const miss = [...new Set([...(sy.missing || []), ...(sy.stale || [])])]; if (!miss.length) S.project.scenes.filter((s) => !s.audio && s.narration).forEach((s) => miss.push(s.id)); startJob(`/api/projects/${S.project.id}/voice`, { scenes: miss.length ? miss : null }); },
  'voice-one': (el) => startJob(`/api/projects/${S.project.id}/voice`, { scenes: [el.dataset.v] }),
  'paper-build': async () => { if (await startJob(`/api/projects/${S.project.id}/paper/build`, { note: note('build') })) { setNote('build', ''); render(); } },
  'paper-continue': () => startJob(`/api/projects/${S.project.id}/paper/build`, { note: '' }),
  'paper-revise': async () => {
    const text = (note('build') || $('#buildNote')?.value || '').trim();
    if (!text) { $('#buildNote')?.focus(); return toast('Hãy viết điều bạn muốn chỉnh vào ô phía trên rồi bấm lại.', true); }
    if (await startJob(`/api/projects/${S.project.id}/paper/build`, { note: text })) { setNote('build', ''); render(); toast('Đã gửi yêu cầu cho đạo diễn. Việc sửa thường mất 10–20 phút, theo dõi ở khung bên dưới.'); }
  },
  'paper-rebuild': async () => { if (!confirm('Dựng lại từ đầu sẽ bỏ thế giới giấy hiện tại và mất thêm 15–40 phút. Tiếp tục?')) return; await api('POST', `/api/projects/${S.project.id}/paper/reset`); await reloadProject(); render(); },
  'paper-replay': () => { const pc = $('.phone iframe')?.contentWindow?.__papercraft; if (pc) { pc.restart(); pc.resume(); } else toast('Cảnh giấy còn đang dựng, chờ vài giây nhé.'); },
  'paper-render': () => startJob(`/api/projects/${S.project.id}/paper/render`),
  'paper-sync': () => startJob(`/api/projects/${S.project.id}/paper/build`, { note: '' }),
  auto: async () => { await flushSave(); const sub = $('#subs'), size = $('#subSize'); startJob(`/api/projects/${S.project.id}/auto`, sub ? { subtitles: sub.checked, sub_size: size?.value } : {}); },
  'gb-images': () => startJob(`/api/projects/${S.project.id}/comfy/images`, {}),
  'gb-wan': () => startJob(`/api/projects/${S.project.id}/comfy/videos`, {}),
  'gb-kb': () => startJob(`/api/projects/${S.project.id}/comfy/videos`, { mode: 'kenburns' }),
  assemble: () => { S.subOn = $('#subs')?.checked ?? true; startJob(`/api/projects/${S.project.id}/assemble`, { subtitles: S.subOn, sub_size: $('#subSize')?.value || 'medium' }); },
  'music-del': async () => { S.project = await api('DELETE', `/api/projects/${S.project.id}/music`); render(); },
  'delete-project': async () => { if (!confirm(`Xoá hẳn dự án «${S.project.title}» cùng mọi file của nó? Không khôi phục được.`)) return; try { await api('DELETE', `/api/projects/${S.project.id}`); location.hash = '#/'; } catch (e) { fail(e); } },
  'job-log': (el) => { const j = S.jobs[el.dataset.id]; j.open = !j.open; renderConsole(); },
  'job-cancel': (el) => api('POST', `/api/jobs/${el.dataset.id}/cancel`).catch(fail),
  'set-director': (el) => { $('#drawer').dataset.dirty = '1'; S.settings.director = el.dataset.v; $$('[data-act="set-director"]').forEach((b) => b.classList.toggle('on', b === el)); },
  'preset-api': (el) => { $('[data-set="api_base"]').value = el.dataset.v; },
  'save-settings': async () => {
    const body = { director: S.settings.director };
    $$('[data-set]').forEach((i) => { body[i.dataset.set] = i.value; });
    try { S.settings = await api('PUT', '/api/settings', body); toast('Đã lưu cài đặt'); closeDrawer(); loadStatus().then(render); } catch (e) { fail(e); }
  },
};
// Actions that start work on the project; while the automatic run works, they wait.
const WORK = new Set(['write-script', 'voice-all', 'voice-one', 'paper-build', 'paper-revise', 'paper-continue', 'paper-rebuild', 'paper-render',
  'paper-sync', 'gb-images', 'gb-wan', 'gb-kb', 'assemble', 'auto', 'blank-script']);
document.addEventListener('click', (e) => {
  if (e.target.id === 'drawer') return closeDrawer();
  const el = e.target.closest('[data-act]');
  if (!el || el.disabled) return;
  if (autoJob() && WORK.has(el.dataset.act)) { e.preventDefault(); return toast('Đang làm tự động các bước, hãy đợi xong hoặc bấm Dừng.', true); }
  const fn = ACT[el.dataset.act];
  if (fn) { e.preventDefault(); Promise.resolve(fn(el)).catch(fail); }
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#drawer').hidden) closeDrawer(); });

loadStatus().then(render);
route();
