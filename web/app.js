const $ = (id) => document.getElementById(id);
const VIEWER_IDS = ['viewer', 'viewer-b'];
const VIEW_ORBIT = {
  front: '0deg 80deg auto',
  'three-quarter': '32deg 74deg auto',
  side: '90deg 80deg auto',
  back: '180deg 80deg auto',
  top: '0deg 10deg auto',
};
const ANGLE_LABEL = { front: '正面', side: '侧面', three_quarter: '斜侧', back: '背面' };
const ANGLE_ORDER = ['front', 'three_quarter', 'side', 'back'];
const STATUS_TEXT = { pending: '生成中', ready: '可预览', failed: '失败' };

const state = {
  slug: '', pinned: 0, comparing: false, layout: 'side', mode: 'model',
  a: 0, b: 0, cut: 50, view: 'three-quarter',
  projects: [], revisions: [], stats: {},
};

const version = (n) => (n ? `v${String(n).padStart(3, '0')}` : '草稿');
const viewer = $('viewer');
const other = $('viewer-b');
const projectURL = (slug) => `/api/projects/${encodeURIComponent(slug)}`;
const revision = (n) => state.revisions.find((r) => r.version === n);
const latest = () => state.revisions.find((r) => r.status === 'ready');
const activeViewers = () => (state.comparing ? [viewer, other] : [viewer]);

async function api(url, options) {
  const response = await fetch(url, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
  return body;
}

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function action(text, fn, cls = '') {
  const button = el('button', text, cls);
  button.onclick = fn;
  return button;
}
function message(text) {
  document.querySelector('.toast')?.remove();
  const node = el('div', text, 'toast show');
  node.setAttribute('role', 'status');
  document.body.append(node);
  setTimeout(() => node.classList.remove('show'), 2600);
  setTimeout(() => node.remove(), 3000);
}
function bytes(n) {
  if (!n) return '—';
  const mb = n / 1024 / 1024;
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
}
function count(n) {
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : String(n);
}
function ago(iso) {
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 90) return '刚刚';
  if (diff < 3600) return `${Math.round(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.round(diff / 3600)} 小时前`;
  if (diff < 7 * 86400) return `${Math.round(diff / 86400)} 天前`;
  return new Date(iso).toLocaleDateString();
}

// Serialize refreshes, then repeat once if updates arrived during the request.
let refreshing = false;
let dirty = false;

// ?project=<slug> makes a view shareable; fall back to the first project only
// when the slug is unknown (deleted, or a stale link).
const requested = new URLSearchParams(location.search).get('project');
if (requested) state.slug = requested;

async function refresh() {
  dirty = true;
  if (refreshing) return;
  refreshing = true;
  try {
    while (dirty) {
      dirty = false;
      const projects = await api('/api/projects');
      if (!projects.some((p) => p.slug === state.slug)) state.slug = projects[0]?.slug || '';
      const slug = state.slug;
      const revisions = slug ? await api(`${projectURL(slug)}/revisions`) : [];
      if (slug !== state.slug) continue;
      const announced = slug === state.slug && state.revisions.length > 0
        ? latest()?.version : undefined;
      state.projects = projects;
      state.revisions = revisions;
      await fetchDraft();
      const fresh = latest()?.version;
      // Pi finishes a revision while the page is open: say so instead of
      // silently swapping the model under the user.
      if (announced && fresh && fresh > announced) {
        message(state.pinned ? `${version(fresh)} 已生成，点「跟随最新版」查看` : `${version(fresh)} 已生成`);
        if (!state.pinned) showOverlay('加载新版本…');
      }
      render();
    }
  } catch (error) {
    message(`刷新失败：${error.message}`);
  } finally { refreshing = false; }
}

function chooseProject(slug) {
  if (state.slug === slug) return;
  history.replaceState(null, '', `?project=${encodeURIComponent(slug)}`);
  Object.assign(state, { slug, pinned: 0, comparing: false, a: 0, b: 0, revisions: [], mode: 'model' });
  render();
  refresh();
}

/* ── render ─────────────────────────────────────────────────────────────── */
function projectCard(p) {
  const button = action('', () => chooseProject(p.slug));
  button.className = p.slug === state.slug ? 'project active' : 'project';
  button.setAttribute('aria-pressed', String(p.slug === state.slug));
  button.title = p.name;

  const thumb = el('span', '', 'project-thumb');
  if (p.previewPath) {
    const img = el('img');
    img.src = p.previewPath;
    img.alt = '';
    img.loading = 'lazy';
    img.decoding = 'async';
    thumb.append(img);
  } else {
    thumb.textContent = (p.name || p.slug).slice(0, 1).toUpperCase();
  }

  const text = el('span', '', 'project-text');
  const meta = p.revisionCount ? `${p.slug} · ${p.revisionCount} 版` : p.slug;
  text.append(el('strong', p.name), el('small', meta));
  button.append(thumb, text);
  return button;
}

function render() {
  const project = state.projects.find((p) => p.slug === state.slug);
  $('projects').replaceChildren(...state.projects.map(projectCard));
  $('projects-empty').hidden = state.projects.length > 0;
  $('project-title').textContent = project?.name || '选择一个项目';
  $('delete-project').hidden = !project;
  const description = project?.description || '在 Pi 中提交模型和修改说明。';
  $('project-description').textContent = description;
  $('project-description').title = description;
  renderHistory();
  renderSelectors();
  renderPreview();
  syncToolbar();
}

function renderHistory() {
  const current = latest()?.version;
  const selected = state.pinned || current;
  const ready = state.revisions.filter((r) => r.status === 'ready').length;
  $('revision-count').textContent = state.revisions.length ? `${ready}/${state.revisions.length} 可预览` : '';
  $('revisions-empty').hidden = state.revisions.length > 0;

  $('revisions').replaceChildren(...state.revisions.map((r) => {
    const classes = ['revision'];
    if (r.version === selected && !state.comparing) classes.push('selected');
    if (r.status === 'failed') classes.push('is-failed');
    if (r.status === 'pending') classes.push('is-pending');
    const card = el('article', '', classes.join(' '));

    const top = el('div', '', 'revision-top');
    top.append(el('span', version(r.version), 'rev-version'));
    if (r.version === current) top.append(el('span', '当前', 'rev-badge is-current'));
    const status = el('span', '', `rev-status ${r.status}`);
    status.append(el('i'), el('span', STATUS_TEXT[r.status] || r.status));
    top.append(status);

    const summary = el('p', r.summary || r.instruction || '（无说明）', 'rev-summary');
    summary.title = r.summary || r.instruction || '';
    card.append(top, summary);

    const thumb = r.previewPaths?.three_quarter || r.previewPaths?.front;
    if (thumb) {
      const img = el('img', '', 'rev-thumb');
      img.src = thumb;
      img.alt = `${version(r.version)} 缩略图`;
      img.loading = 'lazy';
      img.decoding = 'async';
      card.classList.add('has-thumb');
      card.append(img);
    }
    if (r.error) card.append(el('p', r.error, 'rev-err'));

    const foot = el('div', '', 'rev-foot');
    const when = el('span', ago(r.createdAt));
    when.title = new Date(r.createdAt).toLocaleString();
    foot.append(when);
    const spacer = el('span', '', 'spacer');
    foot.append(spacer);

    const actions = el('div', '', 'rev-actions');
    if (r.status === 'ready') {
      actions.append(action('查看', () => {
        state.pinned = r.version;
        state.comparing = false;
        state.draftMode = false;
        state.mode = 'model';
        render();
        $('viewer-title').focus();
      }, r.version === selected && !state.comparing ? 'ghost' : ''));
      if (r.version !== current) {
        actions.append(action('恢复', () => restore(r.version), 'ghost'));
      }
    }
    if (r.status !== 'pending') {
      actions.append(action('删除', () => deleteRevision(r.version), 'ghost danger'));
    }
    foot.append(actions);
    card.append(foot);
    return card;
  }));
}

function renderSelectors() {
  const ready = state.revisions.filter((r) => r.status === 'ready');
  if (!ready.some((r) => r.version === state.a)) state.a = ready[1]?.version || ready[0]?.version || 0;
  if (!ready.some((r) => r.version === state.b)) state.b = ready[0]?.version || 0;
  if (ready.length > 1 && state.a === state.b) {
    state.a = ready[1].version;
    state.b = ready[0].version;
  }
  for (const key of ['a', 'b']) {
    const select = $(`compare-${key}`);
    select.replaceChildren(...ready.map((r) => new Option(version(r.version), r.version)));
    select.value = String(state[key]);
    select.disabled = ready.length < 2;
  }
  $('compare-open').disabled = ready.length < 2 || state.a === state.b;
}

function source(node, path) {
  if (path) {
    if (node.getAttribute('src') !== path) {
      node.setAttribute('src', path);
      if (node === viewer) showOverlay('加载模型…');
    }
  } else node.removeAttribute('src');
}

/* ── preview ────────────────────────────────────────────────────────────── */
let activePair = false;

function renderPreview() {
  const a = revision(state.a), b = revision(state.b);
  const pair = state.comparing && a?.glbPath && b?.glbPath && a.version !== b.version;
  const current = latest();
  // 草稿开着的时候，整个预览区直接指向 data/work 里的最新产物
  const r = draftTarget() || (state.pinned ? revision(state.pinned) : current);
  const single = !pair && r?.status === 'ready';
  const showModel = state.mode === 'model' && (pair || single);

  $('stages').hidden = !showModel;
  $('render-view').hidden = state.mode !== 'render';
  $('viewer-empty').hidden = Boolean(showModel) || state.mode === 'render';
  $('stages').classList.toggle('two', Boolean(pair) && state.layout === 'side');
  $('stages').classList.toggle('swipe', Boolean(pair) && state.layout === 'swipe');
  $('stages').style.setProperty('--cut', `${state.cut}%`);
  $('stage-b').hidden = !pair;
  $('swipe-handle').hidden = !(pair && state.layout === 'swipe');
  $('layout-mode').hidden = !pair;
  $('view-presets').hidden = !showModel;
  $('close-compare').hidden = !pair;
  $('follow').hidden = Boolean(pair || !state.pinned || state.draftMode);
  $('restore').hidden = Boolean(pair || state.draftMode || !single || r.version === current?.version);

  if (activePair && !pair) {
    for (const node of [viewer, other]) {
      node.setAttribute('camera-target', 'auto auto auto');
      node.setAttribute('field-of-view', 'auto');
    }
    applyView('three-quarter', false);
  }
  activePair = Boolean(pair);

  source(viewer, pair ? a.glbPath : single ? r.glbPath : '');
  source(other, pair ? b.glbPath : '');

  $('caption-a').textContent = pair ? `左侧 · ${version(a.version)}` : '';
  $('caption-b').textContent = pair ? `右侧 · ${version(b.version)}` : '';
  $('viewer-title').textContent = pair ? `${version(a.version)} ↔ ${version(b.version)}`
    : r ? `${version(r.version)}` : '模型预览';
  $('stage-sub').textContent = pair ? '对比中'
    : r ? `${STATUS_TEXT[r.status] || r.status}${r.fileSize ? ` · ${bytes(r.fileSize)}` : ''}` : '';

  $('viewer-empty').querySelector('p').textContent = r
    ? (r.error || '等待 Pi 提交这个版本的产物。')
    : '从 Pi 提交首个 GLB 后，模型会显示在这里。';

  $('revision-detail').textContent = pair ? ''
    : r ? `${r.parentVersion ? `基于 ${version(r.parentVersion)} · ` : ''}${r.instruction || ''}` : '';
  renderDraft();

  // File facts describe whatever version the stage is showing.
  const facts = currentTarget();
  $('fact-size').textContent = facts?.fileSize ? bytes(facts.fileSize) : '—';
  const diskPath = facts?.diskPath || '';
  $('fact-path').textContent = diskPath || '—';
  $('fact-path').classList.toggle('is-empty', !diskPath);
  $('fact-path').title = diskPath ? '点击复制路径' : '';

  renderDownloads(r, pair);
  renderStats();
  renderRenders(pair ? [a, b] : r ? [r] : []);
  markPreset(state.view);
}

function renderDownloads(r, pair) {
  const links = [];
  if (pair) {
    const a = revision(state.a), b = revision(state.b);
    if (a?.glbPath) links.push([a.glbPath, `GLB ${version(a.version)}`]);
    if (b?.glbPath) links.push([b.glbPath, `GLB ${version(b.version)}`]);
  } else if (r) {
    links.push([r.glbPath, 'GLB'], [r.scriptPath, '源脚本'], [r.blendPath, 'Blend'], [r.logPath, '日志']);
  }
  $('downloads').replaceChildren(...links.filter(([url]) => url).map(([url, label]) => {
    const a = el('a', label);
    a.href = url;
    a.download = '';
    return a;
  }));
}

function statPair(value, label) {
  const span = el('span');
  span.append(el('b', value), el('span', label));
  return span;
}

function currentTarget() {
  return state.comparing ? revision(state.a) : (state.pinned ? revision(state.pinned) : latest());
}

function renderStats() {
  const target = currentTarget();
  const wrap = $('model-stats');
  if (!target?.glbPath) {
    wrap.replaceChildren();
    $('viewer-meta').textContent = '';
    return;
  }
  $('viewer-meta').textContent = state.mode === 'render' ? ''
    : state.comparing ? '双侧相机联动 · 拖动旋转／滚轮缩放' : '拖动旋转 · 滚轮缩放 · 右键平移';
  const stats = state.stats[target.glbPath];
  if (!stats) {
    wrap.replaceChildren(el('span', '统计中…', 'muted'));
    if (state.mode !== 'render') $('viewer-meta').textContent = '';
    ensureStats(target.glbPath);
    return;
  }
  const separator = el('span', '', 'sep');
  const nodes = [statPair(count(stats.tris), '三角面'), statPair(count(stats.meshes), '网格')];
  if (stats.images) nodes.push(statPair(String(stats.images), '贴图'));
  nodes.push(separator, statPair(bytes(stats.bytes), 'GLB'));
  wrap.replaceChildren(...nodes);
}

// The GLB is already in the HTTP cache from model-viewer; we only read the JSON
// chunk header, so counting costs a parse rather than a second download.
const statsPending = new Set();
async function ensureStats(url) {
  if (statsPending.has(url) || state.stats[url]) return;
  statsPending.add(url);
  try {
    const buffer = await (await fetch(url, { cache: 'force-cache' })).arrayBuffer();
    const head = new DataView(buffer);
    if (head.getUint32(0, true) !== 0x46546c67) throw new Error('not a GLB');
    const jsonLength = head.getUint32(12, true);
    const json = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, jsonLength)));
    let tris = 0;
    for (const mesh of json.meshes || []) {
      for (const prim of mesh.primitives || []) {
        const accessor = json.accessors?.[prim.indices ?? prim.attributes?.POSITION];
        if (accessor) tris += Math.floor(accessor.count / 3);
      }
    }
    state.stats[url] = { tris, meshes: (json.meshes || []).length, images: (json.images || []).length, bytes: buffer.byteLength };
  } catch {
    state.stats[url] = { tris: 0, meshes: 0, images: 0, bytes: 0 };
  } finally {
    statsPending.delete(url);
  }
  if (currentTarget()?.glbPath === url) renderStats();
}

/* ── renders (Blender previews) ─────────────────────────────────────────── */
function renderRenders(revisions) {
  const grid = $('render-view');
  const tiles = [];
  for (const r of revisions) {
    const paths = r.previewPaths || {};
    const angles = ANGLE_ORDER.filter((angle) => paths[angle]);
    for (const angle of angles) {
      const figure = el('figure', '', 'render-tile');
      const img = el('img');
      img.src = paths[angle];
      img.alt = `${version(r.version)} ${ANGLE_LABEL[angle]}`;
      img.loading = 'lazy';
      figure.append(img, el('figcaption', `${version(r.version)} · ${ANGLE_LABEL[angle]}`));
      figure.onclick = () => openLightbox(paths[angle], `${version(r.version)} · ${ANGLE_LABEL[angle]}`);
      tiles.push(figure);
    }
  }
  if (!tiles.length) tiles.push(el('p', revisions.length ? '这个版本没有上传渲染图。' : '选择一个版本查看渲染图。', 'render-empty'));
  grid.replaceChildren(...tiles);
}

function openLightbox(src, caption) {
  $('lightbox-img').src = src;
  $('lightbox-img').alt = caption || '渲染图';
  $('lightbox').hidden = false;
}
$('lightbox').onclick = (event) => {
  if (event.target === $('lightbox') || event.target.id === 'lightbox-close') $('lightbox').hidden = true;
};
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !$('lightbox').hidden) $('lightbox').hidden = true;
});

/* ── camera presets ─────────────────────────────────────────────────────── */
function applyView(name, animate = true) {
  const orbit = VIEW_ORBIT[name] || VIEW_ORBIT['three-quarter'];
  for (const node of activeViewers()) {
    node.setAttribute('camera-target', 'auto auto auto');
    node.setAttribute('field-of-view', 'auto');
    node.setAttribute('camera-orbit', orbit);
    if (!animate) node.jumpCameraToGoal?.();
  }
  state.view = name;
  markPreset(name);
}

function markPreset(name) {
  for (const button of $('view-presets').querySelectorAll('[data-view]')) {
    button.classList.toggle('active', button.dataset.view === name);
  }
}

$('view-presets').onclick = (event) => {
  const button = event.target.closest('[data-view]');
  if (!button) return;
  applyView(button.dataset.view);
};

function syncCamera(from, to) {
  if (!state.comparing || !from.loaded || !to.loaded) return;
  const { theta, phi, radius } = from.getCameraOrbit();
  const { x, y, z } = from.getCameraTarget();
  to.cameraOrbit = `${theta}rad ${phi}rad ${radius}m`;
  to.cameraTarget = `${x}m ${y}m ${z}m`;
  to.fieldOfView = `${from.getFieldOfView()}deg`;
  to.jumpCameraToGoal();
}
for (const [from, to] of [[viewer, other], [other, viewer]]) {
  from.addEventListener('camera-change', (event) => {
    if (event.detail.source === 'user-interaction') {
      markPreset('');
      syncCamera(from, to);
    }
  });
  from.addEventListener('load', () => {
    syncCamera(viewer, other);
    if (from === viewer) hideOverlay();
  });
  from.addEventListener('progress', (event) => {
    if (from !== viewer || from.loaded) return;
    const pct = Math.round((event.detail.totalProgress || 0) * 100);
    if (pct >= 100) return; // the load event is the one that clears the veil
    showOverlay(`加载中 ${pct}%`);
  });
  from.addEventListener('error', () => {
    hideOverlay();
    message('模型无法渲染，请在 Pi 检查 GLB 格式。');
  });
}

let overlayTimer = 0;
function showOverlay(text) {
  $('overlay-text').textContent = text;
  $('stage-overlay').hidden = false;
  clearTimeout(overlayTimer);
  // never let a stalled loader leave a click-blocking veil behind
  overlayTimer = setTimeout(hideOverlay, 30000);
}
function hideOverlay() {
  clearTimeout(overlayTimer);
  $('stage-overlay').hidden = true;
}

/* ── swipe compare ──────────────────────────────────────────────────────── */
const handle = $('swipe-handle');
let dragging = false;

function setCut(percent) {
  state.cut = Math.min(94, Math.max(6, percent));
  $('stages').style.setProperty('--cut', `${state.cut}%`);
}
handle.addEventListener('pointerdown', (event) => {
  dragging = true;
  handle.setPointerCapture(event.pointerId);
  event.preventDefault();
});
handle.addEventListener('pointermove', (event) => {
  if (!dragging) return;
  const box = $('stages').getBoundingClientRect();
  setCut(((event.clientX - box.left) / box.width) * 100);
});
handle.addEventListener('pointerup', () => { dragging = false; });
handle.addEventListener('pointercancel', () => { dragging = false; });
handle.addEventListener('keydown', (event) => {
  if (event.key === 'ArrowLeft') setCut(state.cut - 2);
  if (event.key === 'ArrowRight') setCut(state.cut + 2);
  event.preventDefault();
});

/* ── toolbar wiring ─────────────────────────────────────────────────────── */
function syncToolbar() {
  for (const button of $('stage-mode').querySelectorAll('[data-mode]')) {
    const on = button.dataset.mode === state.mode;
    button.classList.toggle('active', on);
    button.setAttribute('aria-pressed', String(on));
  }
  for (const button of $('layout-mode').querySelectorAll('[data-layout]')) {
    const on = button.dataset.layout === state.layout;
    button.classList.toggle('active', on);
    button.setAttribute('aria-pressed', String(on));
  }
}

$('stage-mode').onclick = (event) => {
  const button = event.target.closest('[data-mode]');
  if (!button) return;
  state.mode = button.dataset.mode;
  syncToolbar();
  renderPreview();
};
$('layout-mode').onclick = (event) => {
  const button = event.target.closest('[data-layout]');
  if (!button) return;
  state.layout = button.dataset.layout;
  syncToolbar();
  renderPreview();
};

for (const key of ['a', 'b']) $(`compare-${key}`).onchange = (event) => {
  state[key] = Number(event.target.value);
  if (state.a === state.b) state.comparing = false;
  $('compare-open').disabled = state.a === state.b;
  renderPreview();
};
$('compare-open').onclick = () => {
  state.comparing = true;
  state.mode = 'model';
  renderHistory();
  syncToolbar();
  renderPreview();
};
$('close-compare').onclick = () => {
  state.comparing = false;
  renderHistory();
  syncToolbar();
  renderPreview();
};
$('follow').onclick = () => { state.pinned = 0; render(); };

async function restore(version_) {
  const { slug } = state;
  if (!version_ || !window.confirm(`以 ${version(version_)} 的模型创建一个新版本？历史版本不会被覆盖。`)) return;
  const button = $('restore');
  button.disabled = true;
  try {
    const created = await api(`${projectURL(slug)}/revisions/${version_}/restore`, { method: 'POST' });
    if (state.slug === slug) state.pinned = 0;
    message(`已从 ${version(version_)} 恢复为 ${version(created.version)}`);
    await refresh();
  } catch (error) { message(error.message); }
  finally { button.disabled = false; }
}
$('restore').onclick = () => restore(state.pinned);

async function deleteRevision(version_) {
  const { slug } = state;
  if (!version_ || !window.confirm(`删除 ${version(version_)}？\n\n只删版本记录；模型文件只有在没有其他版本共用时才会从磁盘移除。`)) return;
  try {
    const report = await api(`${projectURL(slug)}/revisions/${version_}`, { method: 'DELETE' });
    message(report.artifacts
      ? `${version(version_)} 已删除，回收 ${bytes(report.bytes)}`
      : `${version(version_)} 已删除，模型文件仍被其他版本引用`);
    if (state.pinned === version_) state.pinned = 0;
    await refresh();
  } catch (error) { message(error.message); }
}

async function deleteProject() {
  const project = state.projects.find((p) => p.slug === state.slug);
  if (!project) return;
  if (!window.confirm(`删除项目「${project.name}」？\n\n会移除全部 ${state.revisions.length} 个版本记录，以及不再被其他项目引用的模型文件。不可恢复。`)) return;
  try {
    const report = await api(`${projectURL(project.slug)}?confirm=${encodeURIComponent(project.slug)}`, { method: 'DELETE' });
    message(`已删除「${project.name}」：${report.versions} 个版本，回收 ${bytes(report.bytes)}`);
    Object.assign(state, { pinned: 0, comparing: false, revisions: [] });
    history.replaceState(null, '', location.pathname);
    await refresh();
  } catch (error) { message(error.message); }
}
$('delete-project').onclick = deleteProject;

$('refresh').onclick = refresh;

/* ── collapsible rails ─────────────────────────────────────────────────── */
// Collapse state is a UI preference, not data: keep it local to the browser.
const COLLAPSE_KEY = 'bw.rails';
const collapsed = { left: false, right: false };
try { Object.assign(collapsed, JSON.parse(localStorage.getItem(COLLAPSE_KEY) || '{}')); } catch { /* first run */ }

function applyCollapse() {
  const layout = $('layout');
  layout.classList.toggle('is-left-collapsed', Boolean(collapsed.left));
  layout.classList.toggle('is-right-collapsed', Boolean(collapsed.right));
  const projects = $('collapse-projects');
  projects.title = collapsed.left ? '展开项目栏' : '收起项目栏';
  projects.setAttribute('aria-expanded', String(!collapsed.left));
  $('collapse-side').setAttribute('aria-expanded', String(!collapsed.right));
  try { localStorage.setItem(COLLAPSE_KEY, JSON.stringify(collapsed)); } catch { /* private mode */ }
}

$('collapse-projects').onclick = () => { collapsed.left = !collapsed.left; applyCollapse(); };
$('collapse-side').onclick = () => { collapsed.right = true; applyCollapse(); };
$('expand-side').onclick = () => { collapsed.right = false; applyCollapse(); };
applyCollapse();

/* ── compare panel ─────────────────────────────────────────────────────── */
// Collapsed by default: the version list is what gets read every session, the
// compare selectors only when you actually want a diff. Remember the choice.
const COMPARE_KEY = 'bw.compareOpen';
let compareOpen = false;
try { compareOpen = JSON.parse(localStorage.getItem(COMPARE_KEY) || 'false'); } catch { /* first run */ }

function applyCompareOpen() {
  $('compare-panel').classList.toggle('is-open', compareOpen);
  const button = $('toggle-compare');
  button.setAttribute('aria-expanded', String(compareOpen));
  button.title = compareOpen ? '收起版本对比' : '展开版本对比';
  try { localStorage.setItem(COMPARE_KEY, JSON.stringify(compareOpen)); } catch { /* private mode */ }
}

$('toggle-compare').onclick = () => {
  compareOpen = !compareOpen;
  applyCompareOpen();
  if (compareOpen) $('compare-a').focus();
};
applyCompareOpen();

/* ── draft 生成中的模型 ──────────────────────────────────────────────────── */
// 直接读 data/work/<slug>/ 的实时产物。草稿不是版本：不写 revision、不进
// 历史列表、整个 work 目录随时可删。它存在只是为了让「生成中」不再是黑盒。
const DRAFT_POLL = 3000;
const draftKey = (d) => (d ? `${d.files?.['model.glb']?.mtime || 0}:${d.stage || ''}` : '');

async function fetchDraft() {
  const slug = state.slug;
  if (!slug) { state.draft = null; return; }
  try {
    const info = await api(`${projectURL(slug)}/draft`);
    if (slug === state.slug) state.draft = info?.exists ? info : null;
  } catch { /* 服务重启中：下一轮再试，不打断页面 */ }
}

// 轮询而不是 SSE：草稿是几秒一次的临时文件，3 秒一次的小 JSON 比让服务常年
// 盯着 data/work 省事得多。标签页不可见时直接不跑。
async function pollDraft() {
  if (document.hidden || !state.slug) return;
  const before = draftKey(state.draft);
  await fetchDraft();
  if (draftKey(state.draft) === before) return;
  renderDraft();
  if (state.draftMode) renderPreview();
}

function draftTarget() {
  const glb = state.draftMode ? state.draft?.files?.['model.glb'] : null;
  if (!glb) return null;
  const d = state.draft;
  return {
    version: 0, status: 'ready', glbPath: glb.url, fileSize: glb.size,
    createdAt: d.updatedAt, summary: '草稿（生成中）',
    instruction: d.stage ? `草稿 · ${d.stage}` : '模型还在生成，显示草稿区最新产物',
  };
}

function renderDraft() {
  const d = state.draft;
  // 草稿已经提交成版本了（没有 pending，且最新版本比草稿新）就收起来：
  // 屏幕上同时出现「草稿」和一模一样的 v00N 只会让人以为有两份东西
  // 注意用 updatedAt：createdAt 是 begin 的时间，草稿在这之后才写出来
  const last = latest();
  const committed = d && !d.pending && last
    && Date.parse(last.updatedAt || last.createdAt) >= Date.parse(d.updatedAt);
  const show = Boolean(d) && !committed;
  if (state.draftMode && !show) state.draftMode = false;
  $('draft').hidden = !show;
  if (!show) return;
  const thumb = d.files['three-quarter.png'] || d.files['front.png'];
  const img = $('draft-thumb');
  if (thumb) img.src = thumb.url; else img.removeAttribute('src');
  // 没有 pending 版本、且草稿已经凉了几分钟：那是上一轮留下的，不是"正在生成"，
  // 说成「上次草稿」比较诚实
  const stale = !d.pending && d.updatedAt
    && Date.now() - new Date(d.updatedAt).getTime() > 5 * 60 * 1000;
  $('draft').classList.toggle('is-stale', stale);
  $('draft-stage').textContent = d.stage || (stale ? '上次草稿' : '生成中');
  $('draft-stage').title = d.note || d.stage || '';
  const bits = [];
  if (d.pending) bits.push(`对应 ${version(d.pending)}`);
  if (d.note) bits.push(d.note);
  const size = d.files['model.glb']?.size;
  if (size) bits.push(bytes(size));
  if (d.updatedAt) bits.push(`${ago(d.updatedAt)}更新`);
  $('draft-meta').textContent = bits.filter(Boolean).join(' · ');
  const btn = $('draft-view');
  btn.textContent = state.draftMode ? '退出' : '查看';
  btn.disabled = !d.files['model.glb'];
  btn.classList.toggle('is-active', state.draftMode);
}

function setDraftMode(on) {
  state.draftMode = Boolean(on) && Boolean(state.draft?.files?.['model.glb']);
  state.comparing = false;
  state.mode = 'model';
  const url = new URL(location.href);
  if (state.draftMode) url.searchParams.set('draft', '1'); else url.searchParams.delete('draft');
  history.replaceState(null, '', url);
  renderDraft();
  renderPreview();
  if (state.draftMode) $('viewer-title').focus();
}

$('draft-view').onclick = () => setDraftMode(!state.draftMode);

// ?draft=1 可以直接落进草稿视图
if (new URLSearchParams(location.search).get('draft') === '1') {
  fetchDraft().then(() => { if (state.draft) setDraftMode(true); });
}

setInterval(pollDraft, DRAFT_POLL);

$('fact-path').onclick = async () => {
  const path = $('fact-path').textContent;
  if (!path || path === '—') return;
  try {
    await navigator.clipboard.writeText(path);
    message('路径已复制');
  } catch { message(path); }
};

/* ── live updates ───────────────────────────────────────────────────────── */
const connection = $('connection');
const events = new EventSource('/api/events');
events.onopen = () => {
  connection.dataset.state = 'live';
  connection.querySelector('span').textContent = '实时连接正常';
  refresh();
};
events.onerror = () => {
  connection.dataset.state = 'retry';
  connection.querySelector('span').textContent = '重新连接中…';
};
events.onmessage = refresh;

refresh();
