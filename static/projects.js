/* Project Timeline — halaman #/projects dan #/projects/{id}.
   Dipasang oleh app() di index.html lewat ProjectTimeline.init({ root, api, notify }).
   Semua perhitungan (penjadwalan, rollup, bentrok) ada di server; file ini hanya menampilkan & mengirim perubahan. */
(function () {
  'use strict';

  /* ---------- Util tanggal (ISO 'YYYY-MM-DD', UTC) ---------- */
  const p2 = n => String(n).padStart(2, '0');
  const localISO = d => d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate());
  const D = s => new Date(s + 'T00:00:00Z');
  const I = d => d.toISOString().slice(0, 10);
  const addDays = (s, n) => { const d = D(s); d.setUTCDate(d.getUTCDate() + n); return I(d); };
  const diff = (a, b) => Math.round((D(b) - D(a)) / 864e5);
  const dow = s => D(s).getUTCDay();
  const isWE = s => { const g = dow(s); return g === 0 || g === 6; };
  const nextWD = s => { while (isWE(s)) s = addDays(s, 1); return s; };
  function wdCount(a, b) { if (!a || !b || b < a) return 0; let c = 0, d = a; while (d <= b) { if (!isWE(d)) c++; d = addDays(d, 1); } return c; }
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];
  const fmt = s => s ? `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1]}` : '—';
  const fmtY = s => s ? `${fmt(s)} ${s.slice(0, 4)}` : '—';
  const fmtTime = s => s ? `${fmtY(s.slice(0, 10))} ${s.slice(11, 16)}` : '';
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const today = () => localISO(new Date());

  const STATUS = { planned: 'Direncanakan', active: 'Berjalan', on_hold: 'Ditunda', done: 'Selesai', cancelled: 'Dibatalkan' };
  const CATEGORIES = ['Improvement', 'Internal', 'Infrastruktur', 'Dokumentasi', 'Audit', 'Lainnya'];
  const DEP_TYPES = { FS: 'Finish → Start', SS: 'Start → Start', FF: 'Finish → Finish', SF: 'Start → Finish' };
  const DW = { day: 30, week: 13, month: 4.2 };
  const RH = 34;

  const st = {
    root: null, api: null, notify: m => alert(m), pics: [],
    view: 'list', list: null, detail: null, pid: null, sel: null, loading: false, error: '',
    zoom: 'day', showBL: true, showDeps: true, compact: window.innerWidth < 1700, // grid lengkap butuh layar lebar
    collapsed: {}, q: '', status: '', scrolled: false, geo: null,
  };
  const $ = (s, el = st.root) => el.querySelector(s);
  const task = id => st.detail && st.detail.tasks.find(t => t.id === id);
  const needsReason = () => Boolean(st.detail && st.detail.project.baseline_at);

  async function call(method, path, body) {
    return st.api(path, body === undefined ? { method } : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  }

  /* ---------- Routing & load ---------- */
  async function route(hash) {
    const m = /^#\/projects\/(\d+)(?:\?task=(\d+))?/.exec(hash || '');
    if (m) {
      const pid = +m[1];
      if (st.view !== 'detail' || st.pid !== pid) { st.scrolled = false; st.collapsed = {}; }
      st.view = 'detail'; st.pid = pid; st.sel = m[2] ? +m[2] : st.sel;
      if (m[2]) st.scrolled = false;
      await loadDetail();
    } else {
      st.view = 'list';
      await loadList();
    }
  }
  async function loadList() {
    st.loading = true; st.error = ''; render();
    try { st.list = await call('GET', '/api/projects'); } catch (e) { st.error = e.message; }
    st.loading = false; render();
  }
  async function loadDetail() {
    st.loading = true; st.error = ''; if (!st.detail || st.detail.project.id !== st.pid) st.detail = null; render();
    try { setDetail(await call('GET', `/api/projects/${st.pid}`)); } catch (e) { st.error = e.message; }
    st.loading = false; render();
  }
  function setDetail(d) {
    st.detail = d;
    const names = new Set(st.pics);
    d.tasks.forEach(t => t.assignee && names.add(t.assignee));
    if (d.project.owner) names.add(d.project.owner);
    st.pics = [...names].sort((a, b) => a.localeCompare(b));
  }
  async function loadPics() {
    try {
      const rows = await call('GET', '/api/agent-workloads');
      const names = new Set(st.pics);
      rows.forEach(r => names.add(r.agent.replace(/^EXT /, '')));
      st.pics = [...names].sort((a, b) => a.localeCompare(b));
    } catch { /* saran PIC opsional */ }
  }

  /* ---------- Render ---------- */
  function render() {
    if (!st.root) return;
    const g = $('.pt-gantt'); const keep = g ? [g.scrollLeft, g.scrollTop] : null;
    st.root.innerHTML = st.view === 'list' ? listView() : detailView();
    const g2 = $('.pt-gantt');
    if (g2) {
      if (keep && st.scrolled) { g2.scrollLeft = keep[0]; g2.scrollTop = keep[1]; }
      else {
        const sel = st.sel && $(`[data-row="${st.sel}"] .pt-bar, [data-row="${st.sel}"] .pt-ms`);
        const anchor = sel || $('.pt-today', g2);
        // Grid kiri sticky menutupi sebagian area; tengahkan anchor di area timeline yang terlihat.
        const gw = $('.pt-ghead .pt-left', g2).offsetWidth;
        if (anchor) g2.scrollLeft = Math.max(0, anchor.offsetLeft - (g2.clientWidth + gw) / 2);
        st.scrolled = true;
      }
    }
  }

  function listView() {
    if (st.error) return `<div class="empty" style="color:var(--danger)">${esc(st.error)}</div>`;
    if (!st.list) return '<div class="empty">Memuat daftar project…</div>';
    const ps = st.list, sum = k => ps.reduce((a, p) => a + p[k], 0);
    return `
    <div class="pt-note">Project &amp; task <b>di luar daftar CR iTop</b>. Data dibuat langsung di aplikasi dan tidak ikut Sync iTop. Task yang belum selesai ikut tampil di Workload Agent.</div>
    <section class="kpis">
      <div class="kpi"><div class="v">${ps.filter(p => p.status === 'active').length}</div><div class="l">Project berjalan</div></div>
      <div class="kpi"><div class="v">${ps.filter(p => p.status === 'planned').length}</div><div class="l">Project direncanakan</div></div>
      <div class="kpi ${sum('late_count') ? 'bad' : ''}"><div class="v">${sum('late_count')}</div><div class="l">Task melewati tanggal selesai</div></div>
      <div class="kpi ${sum('clash_count') ? 'pt-kpi-warn' : ''}"><div class="v">${sum('clash_count')}</div><div class="l">Task bentrok jadwal PIC</div></div>
    </section>
    <div class="toolbar">
      <input type="search" data-pt="q" placeholder="Cari project, kode, owner, kategori…" value="${esc(st.q)}">
      <select data-pt="status" style="padding:7px 10px;border:1px solid var(--line);border-radius:6px;background:var(--card)"><option value="">Semua status</option>${Object.entries(STATUS).map(([k, v]) => `<option value="${k}" ${st.status === k ? 'selected' : ''}>${v}</option>`).join('')}</select>
      <button class="btn primary" data-act="new-project">+ Project</button>
    </div>
    <section class="panel"><div data-pt="plist">${projectTable()}</div></section>`;
  }
  function projectTable() {
    const q = st.q.trim().toLowerCase();
    const shown = st.list.filter(p => (!st.status || p.status === st.status) &&
      (!q || [p.name, p.code, p.owner, p.category, p.team].join(' ').toLowerCase().includes(q)));
    if (!st.list.length) return '<div class="empty">Belum ada project. Klik <b>+ Project</b> untuk mulai.</div>';
    if (!shown.length) return '<div class="empty">Tidak ada project yang cocok.</div>';
    return `<div style="overflow-x:auto"><table class="pt-tbl"><thead><tr><th>Kode</th><th>Project</th><th>Owner</th><th>Kategori</th><th>Status</th><th>Rentang plan</th><th style="width:170px">Progress</th><th>Perhatian</th></tr></thead><tbody>
    ${shown.map(p => `<tr class="pt-click" data-act="open-project" data-id="${p.id}">
      <td class="meta">${esc(p.code)}</td>
      <td><b>${esc(p.name)}</b><div class="meta">${p.task_count} task · ${p.baseline_at ? 'baseline ' + fmtY(p.baseline_at.slice(0, 10)) : 'belum ada baseline'}</div></td>
      <td>${esc(p.owner || '—')}</td><td>${esc(p.category)}</td>
      <td><span class="pt-chip ${p.status}">${STATUS[p.status] || p.status}</span></td>
      <td style="white-space:nowrap">${fmtY(p.start_date)} → ${fmtY(p.end_date)}</td>
      <td><div style="display:flex;gap:8px;align-items:center"><div class="pt-pbar"><i style="width:${p.progress}%"></i></div><span class="meta">${Math.round(p.progress)}%</span></div></td>
      <td>${p.late_count ? `<span class="pt-badge red">${p.late_count} terlambat</span> ` : ''}${p.clash_count ? `<span class="pt-badge warn">${p.clash_count} bentrok</span>` : ''}${!p.late_count && !p.clash_count ? '<span class="meta">—</span>' : ''}</td>
    </tr>`).join('')}</tbody></table></div>`;
  }

  const varHTML = v => v === null || v === undefined ? '<span class="meta">—</span>'
    : `<span class="${v > 0 ? 'pt-var-pos' : v < 0 ? 'pt-var-neg' : 'pt-var-0'}">${v > 0 ? '+' : ''}${v}</span>`;

  function detailView() {
    const crumb = '<div class="pt-crumb"><a href="#/projects">← Semua project</a></div>';
    if (st.error) return crumb + `<div class="empty" style="color:var(--danger)">${esc(st.error)}</div>`;
    if (!st.detail) return crumb + '<div class="empty">Memuat project…</div>';
    const p = st.detail.project;
    return crumb + `
    <section class="panel pt-head">
      <div style="flex:1;min-width:260px">
        <div class="meta">${esc(p.code)} · ${esc(p.category)}</div>
        <div class="pt-t">${esc(p.name)} <span class="pt-chip ${p.status}" style="vertical-align:3px">${STATUS[p.status] || p.status}</span></div>
        ${p.description ? `<div class="meta" style="margin-top:2px;white-space:pre-wrap">${esc(p.description)}</div>` : ''}
        <div class="pt-facts">
          <div><b>Owner</b>${esc(p.owner || '—')}</div><div><b>Team</b>${esc(p.team || '—')}</div>
          <div><b>Rencana</b>${fmtY(p.start_date)} → ${fmtY(p.end_date)}</div>
          <div><b>Progress</b>${Math.round(p.progress)}%</div>
          <div><b>Baseline</b>${p.baseline_at ? fmtTime(p.baseline_at) : 'belum diset'}</div>
          <div><b>Selisih finish vs baseline</b>${p.variance === null ? '—' : varHTML(p.variance) + ' hari kerja'}</div>
        </div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn" data-act="edit-project">Edit project</button>
        <button class="btn" data-act="set-baseline" title="Simpan plan saat ini sebagai acuan. Setelah baseline diset, setiap perubahan jadwal wajib diberi alasan.">${p.baseline_at ? 'Perbarui baseline' : 'Set baseline'}</button>
      </div>
    </section>
    <div class="toolbar">
      <button class="btn" data-act="add" data-kind="group">+ Group</button>
      <button class="btn primary" data-act="add" data-kind="task">+ Task</button>
      <button class="btn" data-act="add" data-kind="milestone">+ Milestone ◆</button>
      <span class="pt-spacer"></span>
      <div class="pt-seg">${[['day', 'Hari'], ['week', 'Minggu'], ['month', 'Bulan']].map(([k, l]) => `<button data-act="zoom" data-z="${k}" class="${st.zoom === k ? 'on' : ''}">${l}</button>`).join('')}</div>
      <label class="meta"><input type="checkbox" data-pt="showBL" ${st.showBL ? 'checked' : ''}> Baseline</label>
      <label class="meta"><input type="checkbox" data-pt="showDeps" ${st.showDeps ? 'checked' : ''}> Dependency</label>
      <label class="meta"><input type="checkbox" data-pt="compact" ${st.compact ? 'checked' : ''}> Grid ringkas</label>
    </div>
    <div class="pt-legend">
      <span><i class="pt-sw" style="background:var(--primary)"></i>Progress</span>
      <span><i class="pt-sw" style="background:var(--pt-soft)"></i>Sisa plan</span>
      <span><i class="pt-sw" style="background:var(--pt-bl);height:5px"></i>Baseline</span>
      <span><i class="pt-sw" style="background:var(--danger)"></i>Terlambat</span>
      <span><i class="pt-sw" style="outline:2px dashed var(--pt-warn);background:transparent"></i>Bentrok jadwal PIC</span>
      <span>◆ Milestone</span>
      <span style="border-left:2px dashed var(--danger);padding-left:5px">Hari ini</span>
      <span>· Geser bar untuk ubah jadwal, tarik ujung kanan untuk ubah durasi, klik untuk edit.</span>
    </div>
    <section class="panel" style="padding:0;overflow:hidden">${ganttHTML()}</section>
    <div class="pt-cols2">
      <section class="panel"><h2>Bentrok jadwal PIC</h2>${clashPanel()}</section>
      <section class="panel"><h2>Riwayat perubahan rencana</h2>${replanPanel()}</section>
    </div>`;
  }

  function columns() {
    const all = [
      { k: 'wbs', l: 'WBS', w: 44 }, { k: 'name', l: 'Nama task', w: 250 }, { k: 'pic', l: 'PIC', w: 120, d: 1 },
      { k: 'start', l: 'Mulai', w: 116 }, { k: 'end', l: 'Selesai', w: 116 }, { k: 'dur', l: 'Durasi', w: 54, d: 1, r: 1 },
      { k: 'pct', l: '%', w: 58, r: 1 }, { k: 'pred', l: 'Predecessor', w: 92, d: 1 }, { k: 'var', l: 'Δ BL', w: 50, d: 1, r: 1 },
    ];
    return st.compact ? all.filter(c => !c.d) : all;
  }

  function visibleRows() {
    return st.detail.tasks.filter(t => !(t.parent_id && st.collapsed[t.parent_id]));
  }

  function ganttHTML() {
    const all = st.detail.tasks;
    if (!all.length) return '<div class="empty">Belum ada task. Mulai dengan <b>+ Group</b>, <b>+ Task</b>, atau <b>+ Milestone</b>.</div>';
    const list = visibleRows(), wbs = Object.fromEntries(all.map(t => [t.id, t.wbs])), T = st.detail.today || today();
    let lo = T, hi = T;
    all.forEach(t => {
      [t.start_date, t.baseline_start].forEach(d => { if (d && d < lo) lo = d; });
      [t.end_date, t.baseline_end].forEach(d => { if (d && d > hi) hi = d; });
    });
    let rs = addDays(lo, -3), re = addDays(hi, 10);
    if (st.zoom !== 'day') while (dow(rs) !== 1) rs = addDays(rs, -1);
    if (st.zoom === 'month') { rs = rs.slice(0, 8) + '01'; re = addDays(addDays(re.slice(0, 8) + '01', 32).slice(0, 8) + '01', -1); }
    const dw = DW[st.zoom], n = diff(rs, re) + 1, W = Math.round(n * dw), x = d => diff(rs, d) * dw;
    st.geo = { rs, dw };
    const cols = columns(), GW = cols.reduce((a, c) => a + c.w, 0);

    let top = '', bot = '', bg = '';
    for (let i = 0, d = rs; i < n; i++, d = addDays(d, 1)) {
      const X = i * dw;
      if (i === 0 || d.slice(8) === '01') {
        const endM = addDays(addDays(d.slice(0, 8) + '01', 32).slice(0, 8) + '01', -1);
        top += `<div class="pt-hl top" style="left:${X}px;width:${(Math.min(diff(d, endM), diff(d, re)) + 1) * dw}px">${MON[+d.slice(5, 7) - 1]} ${d.slice(0, 4)}</div>`;
        if (st.zoom === 'month') bg += `<div class="sep" style="left:${X}px"></div>`;
      }
      if (st.zoom === 'day') {
        bot += `<div class="pt-hl ${d === T ? 'today' : isWE(d) ? 'we' : ''}" style="left:${X}px;width:${dw}px;justify-content:center;padding:0">${+d.slice(8)}</div>`;
        bg += `<div class="sep" style="left:${X}px;opacity:.5"></div>`;
      }
      if (st.zoom === 'week' && dow(d) === 1) { bot += `<div class="pt-hl" style="left:${X}px;width:${7 * dw}px">${fmt(d)}</div>`; bg += `<div class="sep" style="left:${X}px"></div>`; }
      if (st.zoom !== 'month' && dow(d) === 6) bg += `<div class="we" style="left:${X}px;width:${2 * dw}px"></div>`;
    }
    const head = `<div class="pt-ghead"><div class="pt-left">${cols.map(c => `<div class="pt-c ${c.r ? 'r' : ''}" style="width:${c.w}px">${c.l}</div>`).join('')}</div>
      <div class="pt-right" style="width:${W}px"><div class="pt-hrow top">${top}</div><div class="pt-hrow bot">${bot}</div></div></div>`;

    const geom = new Map();
    const body = list.map((t, idx) => {
      const clash = t.clash_with && t.clash_with.length;
      const preds = t.predecessors.map(d => {
        let s = wbs[d.pred_id] || '?'; if (d.type !== 'FS' || d.lag_days) s += d.type; if (d.lag_days) s += (d.lag_days > 0 ? '+' : '') + d.lag_days;
        return s; }).join(', ');
      const cell = {
        wbs: `<span class="meta">${t.wbs}</span>`,
        name: `<span style="width:${t.depth * 16}px;flex:none"></span>${t.kind === 'group' ? `<button class="pt-tog" data-act="collapse" data-id="${t.id}" aria-label="Lipat/buka group">${st.collapsed[t.id] ? '▸' : '▾'}</button>` : t.kind === 'milestone' ? '<span style="font-size:11px">◆</span>' : ''}
          <button class="pt-nm" data-act="open-task" data-id="${t.id}" title="${esc(t.name)}">${esc(t.name)}</button>
          ${t.late ? '<span class="pt-late-ic" title="Melewati tanggal selesai">!</span>' : ''}${clash ? `<span class="pt-warn-ic" title="${esc((t.assignee || '') + ' bentrok dengan: ' + t.clash_with.join(', '))}">⚠</span>` : ''}`,
        pic: `<span title="${esc(t.assignee)}" style="overflow:hidden;text-overflow:ellipsis">${esc(t.assignee || '')}</span>`,
        start: t.kind === 'group' ? fmt(t.start_date) : `<input type="date" data-f="start_date" data-id="${t.id}" value="${t.start_date || ''}" aria-label="Plan mulai ${esc(t.name)}">`,
        end: t.kind === 'group' ? fmt(t.end_date) : t.kind === 'milestone' ? `<span class="meta" style="padding-left:4px">${fmt(t.end_date)}</span>` : `<input type="date" data-f="end_date" data-id="${t.id}" value="${t.end_date || ''}" min="${t.start_date || ''}" aria-label="Plan selesai ${esc(t.name)}">`,
        dur: t.duration === null ? '' : t.duration + ' h',
        pct: t.kind === 'group' ? Math.round(t.progress) + '%' : t.kind === 'milestone' ? `<input type="checkbox" data-f="msdone" data-id="${t.id}" ${t.progress >= 100 ? 'checked' : ''} title="Tercapai" aria-label="Milestone tercapai">` : `<input type="number" min="0" max="100" step="5" data-f="progress" data-id="${t.id}" value="${Math.round(t.progress)}" aria-label="Progress ${esc(t.name)}">`,
        pred: `<span class="meta">${esc(preds)}</span>`,
        var: varHTML(t.variance),
      };
      const left = cols.map(c => `<div class="pt-c ${c.r ? 'r' : ''}" style="width:${c.w}px">${cell[c.k]}</div>`).join('');
      let bars = '';
      if (t.start_date && t.end_date) {
        const L = x(t.start_date), Wd = (diff(t.start_date, t.end_date) + 1) * dw, y = idx * RH + RH / 2;
        if (st.showBL && t.baseline_start && t.kind !== 'group') {
          bars += t.kind === 'milestone'
            ? `<div class="pt-bl ms" style="left:${x(t.baseline_start) + dw / 2 - 5}px" title="Baseline ${fmtY(t.baseline_start)}"></div>`
            : `<div class="pt-bl" style="left:${x(t.baseline_start)}px;width:${(diff(t.baseline_start, t.baseline_end) + 1) * dw}px" title="Baseline ${fmt(t.baseline_start)} → ${fmt(t.baseline_end)}"></div>`;
        }
        const tip = `${t.name} · ${fmt(t.start_date)} → ${fmt(t.end_date)} · ${t.kind === 'milestone' ? 'milestone' : t.duration + ' hari kerja'} · ${Math.round(t.progress)}%${t.assignee ? ' · ' + t.assignee : ''}`;
        if (t.kind === 'group') {
          bars += `<div class="pt-bar group ${t.late ? 'late' : ''}" style="left:${L}px;width:${Wd}px" title="${esc(tip)}"><i style="width:${t.progress}%"></i></div>
            <div class="pt-blabel" style="left:${L + Wd + 8}px;font-weight:600">${Math.round(t.progress)}%</div>`;
          geom.set(t.id, { y, l: L, r: L + Wd });
        } else if (t.kind === 'milestone') {
          const cx = L + dw / 2;
          bars += `<div class="pt-ms ${t.progress >= 100 ? 'done' : t.late ? 'late' : ''}" data-drag="move" data-id="${t.id}" style="left:${cx - 7}px" title="${esc(tip)}"></div>
            <div class="pt-blabel" style="left:${cx + 12}px">${esc(t.name)} · ${fmt(t.start_date)}</div>`;
          geom.set(t.id, { y, l: cx - 8, r: cx + 8 });
        } else {
          bars += `<div class="pt-bar task ${t.progress >= 100 ? 'done' : t.late ? 'late' : ''} ${clash ? 'clash' : ''}" data-drag="move" data-id="${t.id}" style="left:${L}px;width:${Wd}px" title="${esc(tip)}"><i style="width:${t.progress}%"></i><span class="pt-handle" data-drag="resize" data-id="${t.id}"></span></div>
            <div class="pt-blabel" style="left:${L + Wd + 8}px">${Math.round(t.progress)}%${t.assignee ? ' · ' + esc(t.assignee) : ''}</div>`;
          geom.set(t.id, { y, l: L, r: L + Wd });
        }
      }
      return `<div class="pt-row kind-${t.kind} ${st.sel === t.id ? 'sel' : ''}" data-row="${t.id}"><div class="pt-left">${left}</div><div class="pt-right" style="width:${W}px">${bars}</div></div>`;
    }).join('');

    let paths = '';
    if (st.showDeps) all.forEach(s => s.predecessors.forEach(d => {
      const a = geom.get(d.pred_id), b = geom.get(s.id); if (!a || !b) return;
      const fromR = d.type === 'FS' || d.type === 'FF', toL = d.type === 'FS' || d.type === 'SS';
      const x1 = fromR ? a.r : a.l, y1 = a.y, x2 = toL ? b.l : b.r, y2 = b.y;
      const out = fromR ? 8 : -8, ax = toL ? x2 - 8 : x2 + 8, ymid = y2 > y1 ? y2 - RH / 2 : y2 + RH / 2;
      const end = toL ? x2 - 1 : x2 + 1;
      paths += `<path d="${toL && x1 + out <= x2 - 6 ? `M${x1} ${y1} H${x1 + out} V${y2} H${end}` : `M${x1} ${y1} H${x1 + out} V${ymid} H${ax} V${y2} H${end}`}" marker-end="url(#pt-ah)"/>`;
    }));
    const H = list.length * RH;
    return `<div class="pt-gantt"><div class="pt-inner ${st.showBL ? 'pt-bl-on' : ''}" style="width:${GW + W}px">${head}
      <div class="pt-body" style="height:${H}px"><div class="pt-bg" style="left:${GW}px;width:${W}px">${bg}</div>
      <svg class="pt-deps" style="left:${GW}px" width="${W}" height="${H}"><defs><marker id="pt-ah" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L8 4 L0 8 z" fill="#8a96a6"/></marker></defs>${paths}</svg>
      <div class="pt-today" style="left:${GW + x(T) + dw / 2}px"></div>${body}</div></div></div>`;
  }

  function clashPanel() {
    const rows = st.detail.tasks.filter(t => t.clash_with && t.clash_with.length);
    const intro = '<div class="meta" style="margin-bottom:8px">Task yang belum selesai dibandingkan dengan Work Order CR, tiket Incident/Request aktif, dan task project lain milik PIC yang sama (nama dicocokkan tanpa huruf besar/kecil dan prefix "EXT").</div>';
    if (!rows.length) return intro + '<div class="empty" style="padding:16px">Tidak ada PIC di project ini yang jadwalnya bentrok.</div>';
    return intro + `<table class="pt-tbl" style="font-size:12px"><thead><tr><th>Task</th><th>PIC</th><th>Bentrok dengan</th></tr></thead><tbody>
      ${rows.map(t => `<tr><td><button class="pt-link" data-act="open-task" data-id="${t.id}">${t.wbs} ${esc(t.name)}</button><div class="meta">${fmt(t.start_date)} → ${fmt(t.end_date)}</div></td>
        <td>${esc(t.assignee)}</td><td>${t.clash_with.map(esc).join('<br>')}</td></tr>`).join('')}
      </tbody></table><div style="margin-top:8px"><a class="pt-link" href="#/agent-workloads">Buka Workload Agent →</a></div>`;
  }

  function replanPanel() {
    const list = st.detail.replans;
    if (!list.length) return '<div class="empty" style="padding:16px">Belum ada perubahan jadwal. Setiap perubahan plan date (input, drag, atau otomatis karena dependency) tercatat di sini.</div>';
    return `<div style="max-height:380px;overflow:auto"><table class="pt-tbl" style="font-size:12px"><thead><tr><th>Waktu</th><th>Task</th><th>Dari</th><th>Menjadi</th><th>Alasan</th></tr></thead><tbody>
    ${list.map(r => `<tr><td class="meta" style="white-space:nowrap">${fmtTime(r.changed_at)}</td>
      <td>${esc(r.wbs || '')} ${esc(r.task_name || '')}</td>
      <td style="white-space:nowrap">${fmt(r.old_start)} → ${fmt(r.old_end)}</td>
      <td style="white-space:nowrap"><b>${fmt(r.new_start)} → ${fmt(r.new_end)}</b></td>
      <td>${r.auto ? `<span class="meta">${esc(r.reason || '')}</span>` : esc(r.reason || '')} <button class="pt-link" data-act="reason" data-id="${r.id}">${r.reason ? 'ubah' : '+ isi alasan'}</button></td></tr>`).join('')}
    </tbody></table></div>`;
  }

  /* ---------- Dialog ---------- */
  let dlg;
  function dialog(html) { dlg.innerHTML = html; dlg.showModal(); const f = dlg.querySelector('input,select,textarea'); if (f) f.focus(); }
  const picList = () => `<datalist id="pt-pics">${st.pics.map(n => `<option value="${esc(n)}">`).join('')}</datalist>`;

  function predRow(d = {}, selfId = null) {
    const opts = st.detail.tasks.filter(t => t.kind !== 'group' && t.id !== selfId);
    return `<div class="pt-pred"><select data-p="pred" aria-label="Predecessor"><option value="">— pilih task —</option>${opts.map(t => `<option value="${t.id}" ${d.pred_id === t.id ? 'selected' : ''}>${t.wbs} ${esc(t.name)}</option>`).join('')}</select>
      <select data-p="type" aria-label="Jenis dependency">${Object.entries(DEP_TYPES).map(([k, v]) => `<option value="${k}" ${(d.type || 'FS') === k ? 'selected' : ''}>${k} · ${v}</option>`).join('')}</select>
      <input type="number" data-p="lag" value="${d.lag_days || 0}" title="Lag (hari kerja, boleh negatif)" aria-label="Lag hari kerja">
      <button type="button" class="pt-x" data-act="del-pred" title="Hapus" aria-label="Hapus predecessor">×</button></div>`;
  }

  function openTask(id, kind) {
    const t = id ? task(id) : null, k = t ? t.kind : kind;
    if (t) { st.sel = t.id; render(); }
    const groups = st.detail.tasks.filter(x => x.kind === 'group');
    let parent = t ? t.parent_id : null;
    if (!t && k !== 'group' && st.sel) { const s = task(st.sel); if (s) parent = s.kind === 'group' ? s.id : s.parent_id; }
    const start = t ? t.start_date : nextWD(today());
    let end = t ? t.end_date : start; if (!t && k === 'task') { end = start; for (let i = 0; i < 2;) { end = addDays(end, 1); if (!isWE(end)) i++; } }
    const label = { group: 'Group', task: 'Task', milestone: 'Milestone' }[k];
    dialog(`<form data-form="task" data-id="${t ? t.id : ''}" data-kind="${k}">
      <div class="pt-dlg-h">${t ? 'Edit' : 'Tambah'} ${label}${t ? ` <span class="meta">&nbsp;WBS ${t.wbs}</span>` : ''}<span class="pt-spacer"></span><button type="button" class="pt-x" data-act="close" style="color:var(--muted)" aria-label="Tutup">×</button></div>
      <div class="pt-dlg-b">
        <label class="full">Nama ${label.toLowerCase()}<input name="name" required maxlength="200" value="${esc(t ? t.name : '')}" placeholder="${k === 'group' ? 'mis. Persiapan' : k === 'milestone' ? 'mis. Go-live' : 'mis. Konfigurasi server'}"></label>
        ${k === 'group' ? '<div class="full pt-hint">Tanggal dan % group dihitung otomatis dari task di dalamnya.</div>' : `
        <label>Group (parent)<select name="parent"><option value="">— tanpa group —</option>${groups.map(g => `<option value="${g.id}" ${parent === g.id ? 'selected' : ''}>${g.wbs} ${esc(g.name)}</option>`).join('')}</select></label>
        <label>PIC<input name="assignee" list="pt-pics" maxlength="200" value="${esc(t ? t.assignee : '')}" placeholder="ketik bebas atau pilih">${picList()}</label>
        <label>${k === 'milestone' ? 'Tanggal' : 'Plan mulai'}<input type="date" name="start" required value="${start}"></label>
        ${k === 'milestone'
          ? `<label>Status<select name="msdone"><option value="0">Belum tercapai</option><option value="100" ${t && t.progress >= 100 ? 'selected' : ''}>Tercapai</option></select></label>`
          : `<label>Plan selesai<input type="date" name="end" required value="${end}"></label>
             <label>Progress (%)<input type="number" name="progress" min="0" max="100" step="5" value="${t ? Math.round(t.progress) : 0}"></label>
             <div class="pt-hint" style="align-self:end">Durasi: <b data-pt="dur">${wdCount(start, end)}</b> hari kerja</div>`}
        ${t && t.baseline_start ? `<div class="full pt-hint">Baseline: ${fmtY(t.baseline_start)} → ${fmtY(t.baseline_end)} · selisih ${varHTML(t.variance)} hari kerja</div>` : ''}
        ${t && needsReason() ? `<label class="full">Alasan perubahan jadwal <span class="pt-hint">(wajib bila tanggal berubah — baseline sudah diset)</span><input name="reason" maxlength="1000" placeholder="mis. menunggu approval vendor"></label>` : ''}
        <div class="full"><div class="pt-hint" style="margin-bottom:6px">Predecessor — task ini menunggu task berikut. Jadwalnya otomatis maju/mundur mengikuti predecessor (lag dalam hari kerja).</div>
          <div data-pt="preds">${(t ? t.predecessors : []).map(d => predRow(d, t.id)).join('')}</div>
          <button type="button" class="btn" style="padding:3px 9px;font-size:12px" data-act="add-pred">+ Tambah predecessor</button></div>
        <label class="full">Catatan<textarea name="notes">${esc(t ? t.notes : '')}</textarea></label>`}
      </div>
      <div class="pt-dlg-f">
        ${t ? `<button type="button" class="btn danger" data-act="del-task">Hapus</button>
               <button type="button" class="btn" data-act="move" data-dir="-1" title="Naikkan urutan" aria-label="Naikkan urutan">↑</button>
               <button type="button" class="btn" data-act="move" data-dir="1" title="Turunkan urutan" aria-label="Turunkan urutan">↓</button>` : ''}
        <span class="pt-spacer"></span>
        <button type="button" class="btn" data-act="close">Batal</button>
        <button type="submit" class="btn primary">Simpan</button>
      </div></form>`);
  }

  async function saveTask(form) {
    const f = new FormData(form), id = +form.dataset.id || null, kind = form.dataset.kind;
    const name = (f.get('name') || '').trim(); if (!name) return st.notify('Nama wajib diisi');
    const preds = [...form.querySelectorAll('.pt-pred')].map(r => ({ pred_id: +r.querySelector('[data-p=pred]').value, type: r.querySelector('[data-p=type]').value, lag_days: +r.querySelector('[data-p=lag]').value || 0 })).filter(d => d.pred_id);
    let body = { name, notes: f.get('notes') || null };
    if (kind !== 'group') {
      const start = f.get('start'), end = kind === 'milestone' ? start : f.get('end');
      if (!start || !end) return st.notify('Tanggal wajib diisi');
      if (end < start) return st.notify('Plan selesai tidak boleh sebelum plan mulai');
      Object.assign(body, { parent_id: f.get('parent') ? +f.get('parent') : null, assignee: (f.get('assignee') || '').trim() || null,
        start_date: start, end_date: end, progress: kind === 'milestone' ? +f.get('msdone') : Math.max(0, Math.min(100, +f.get('progress') || 0)) });
    }
    try {
      if (!id) {
        const d = await call('POST', `/api/projects/${st.pid}/tasks`, { kind, ...body, predecessors: kind === 'group' ? [] : preds });
        setDetail(d);
        const created = d.tasks.filter(t => t.name === name).sort((a, b) => b.id - a.id)[0];
        if (created) { st.sel = created.id; if (kind !== 'group' && created.start_date !== body.start_date) st.notify(`Jadwal disesuaikan ke ${fmt(created.start_date)} mengikuti predecessor`); }
      } else {
        const t = task(id), patch = { name: body.name, notes: body.notes };
        if (kind !== 'group') {
          Object.assign(patch, { parent_id: body.parent_id, assignee: body.assignee, progress: body.progress });
          const datesChanged = body.start_date !== t.start_date || body.end_date !== t.end_date;
          if (body.start_date !== t.start_date) patch.start_date = body.start_date;
          if (body.end_date !== t.end_date && kind !== 'milestone') patch.end_date = body.end_date;
          const norm = a => JSON.stringify(a.map(d => [d.pred_id, d.type, d.lag_days]).sort());
          const predsChanged = norm(preds) !== norm(t.predecessors);
          if (predsChanged) patch.predecessors = preds;
          const reason = (f.get('reason') || '').trim();
          if (needsReason() && (datesChanged || predsChanged)) {
            if (datesChanged && !reason) return st.notify('Baseline sudah diset: isi alasan perubahan jadwal');
            patch.reason = reason || 'Perubahan predecessor';
          }
          const d = await call('PATCH', `/api/project-tasks/${id}`, patch);
          setDetail(d); afterChange(d, id, patch.start_date);
        } else {
          setDetail(await call('PATCH', `/api/project-tasks/${id}`, patch));
        }
      }
      dlg.close(); render();
    } catch (e) { st.notify(e.message); }
  }

  function openProject(edit) {
    const p = edit ? st.detail.project : null;
    dialog(`<form data-form="project" data-id="${p ? p.id : ''}">
      <div class="pt-dlg-h">${p ? 'Edit project' : 'Project baru'}<button type="button" class="pt-x" data-act="close" style="color:var(--muted)" aria-label="Tutup">×</button></div>
      <div class="pt-dlg-b">
        <label class="full">Nama project<input name="name" required maxlength="200" value="${esc(p ? p.name : '')}" placeholder="mis. Migrasi server report"></label>
        <label>Kode<input name="code" maxlength="30" value="${esc(p ? p.code : '')}" placeholder="otomatis PRJ-${today().slice(0, 4)}-nnn"></label>
        <label>Kategori<select name="category">${CATEGORIES.map(c => `<option ${p && p.category === c ? 'selected' : ''}>${c}</option>`).join('')}</select></label>
        <label>Owner / PIC project<input name="owner" list="pt-pics" maxlength="200" value="${esc(p ? p.owner : '')}" placeholder="ketik bebas">${picList()}</label>
        <label>Team<input name="team" maxlength="100" value="${esc(p ? p.team : '')}"></label>
        <label>Status<select name="status">${Object.entries(STATUS).map(([k, v]) => `<option value="${k}" ${(p ? p.status : 'planned') === k ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
        <label class="full">Deskripsi<textarea name="description">${esc(p ? p.description : '')}</textarea></label>
      </div>
      <div class="pt-dlg-f">${p ? '<button type="button" class="btn danger" data-act="del-project">Hapus project</button>' : ''}<span class="pt-spacer"></span>
        <button type="button" class="btn" data-act="close">Batal</button><button type="submit" class="btn primary">Simpan</button></div></form>`);
  }
  async function saveProject(form) {
    const f = Object.fromEntries(new FormData(form)), id = +form.dataset.id || null;
    if (!f.name.trim()) return st.notify('Nama wajib diisi');
    const body = { name: f.name.trim(), code: f.code.trim() || null, category: f.category, owner: f.owner.trim() || null,
      team: f.team.trim() || null, status: f.status, description: f.description || null };
    try {
      if (id) { if (!body.code) delete body.code; setDetail(await call('PATCH', `/api/projects/${id}`, body)); dlg.close(); render(); }
      else { const d = await call('POST', '/api/projects', body); dlg.close(); location.hash = `#/projects/${d.project.id}`; }
    } catch (e) { st.notify(e.message); }
  }

  function askReason(title) {
    return new Promise(resolve => {
      dialog(`<form data-form="reason">
        <div class="pt-dlg-h">Alasan perubahan jadwal</div>
        <div class="pt-dlg-b"><div class="full pt-hint">${esc(title)}<br>Baseline project sudah diset, jadi setiap perubahan plan date wajib diberi alasan.</div>
          <label class="full">Alasan<textarea name="reason" required maxlength="1000" placeholder="mis. menunggu approval budget"></textarea></label></div>
        <div class="pt-dlg-f"><span class="pt-spacer"></span><button type="button" class="btn" data-act="close">Batal</button><button type="submit" class="btn primary">Simpan perubahan</button></div></form>`);
      const form = dlg.querySelector('form');
      const done = v => { dlg.removeEventListener('close', onClose); resolve(v); };
      const onClose = () => done(null);
      dlg.addEventListener('close', onClose);
      form.addEventListener('submit', e => {
        e.preventDefault(); e.stopPropagation();
        const v = form.reason.value.trim(); if (!v) return;
        dlg.removeEventListener('close', onClose); dlg.close(); resolve(v);
      });
    });
  }

  /* Ubah tanggal dari grid/drag: minta alasan bila baseline sudah diset, lalu kirim ke server. */
  async function changeDates(t, patch, label) {
    if (needsReason()) {
      const reason = await askReason(`${t.wbs} ${t.name}: ${label}`);
      if (reason === null) { render(); return; }
      patch.reason = reason;
    }
    try { const d = await call('PATCH', `/api/project-tasks/${t.id}`, patch); setDetail(d); afterChange(d, t.id, patch.start_date); }
    catch (e) { st.notify(e.message); }
    render();
  }
  function afterChange(d, id, wantStart) {
    const msgs = [];
    const t = d.tasks.find(x => x.id === id);
    if (t && wantStart && t.start_date !== wantStart) msgs.push(`Dibatasi dependency: mulai paling cepat ${fmt(t.start_date)}`);
    if (d.shifted.length) msgs.push(`${d.shifted.length} task lain ikut digeser mengikuti dependency`);
    if (msgs.length) st.notify(msgs.join(' · '));
  }

  /* ---------- Event ---------- */
  async function onClick(e) {
    const el = e.target.closest('[data-act]'); if (!el || !st.root.contains(el) && !dlg.contains(el)) return;
    const act = el.dataset.act, id = +el.dataset.id || null, form = dlg.querySelector('form');
    try {
      switch (act) {
        case 'open-project': location.hash = `#/projects/${id}`; break;
        case 'new-project': openProject(false); break;
        case 'edit-project': openProject(true); break;
        case 'del-project':
          if (!confirm('Hapus project beserta semua task, dependency, dan riwayatnya?')) break;
          await call('DELETE', `/api/projects/${st.pid}`); dlg.close(); st.detail = null; location.hash = '#/projects'; break;
        case 'set-baseline': {
          const p = st.detail.project;
          if (p.baseline_at && !confirm('Baseline lama akan diganti dengan plan saat ini. Lanjutkan?')) break;
          setDetail(await call('POST', `/api/projects/${st.pid}/baseline`)); render();
          st.notify('Baseline disimpan. Perubahan jadwal berikutnya wajib diberi alasan.'); break;
        }
        case 'add': openTask(null, el.dataset.kind); break;
        case 'zoom': st.zoom = el.dataset.z; st.scrolled = false; render(); break;
        case 'collapse': st.collapsed[id] = !st.collapsed[id]; render(); break;
        case 'open-task': openTask(id); break;
        case 'close': dlg.close(); break;
        case 'add-pred': dlg.querySelector('[data-pt=preds]').insertAdjacentHTML('beforeend', predRow({}, +form.dataset.id || null)); break;
        case 'del-pred': el.closest('.pt-pred').remove(); break;
        case 'del-task': {
          const t = task(+form.dataset.id);
          const kids = st.detail.tasks.filter(x => x.parent_id === t.id).length;
          if (!confirm(t.kind === 'group' && kids ? `Hapus group "${t.name}" beserta ${kids} task di dalamnya?` : `Hapus "${t.name}"?`)) break;
          const d = await call('DELETE', `/api/project-tasks/${t.id}`); setDetail(d); dlg.close(); st.sel = null;
          if (d.shifted.length) st.notify(`${d.shifted.length} task ikut digeser karena dependency-nya hilang`);
          render(); break;
        }
        case 'move': setDetail(await call('POST', `/api/project-tasks/${+form.dataset.id}/move`, { direction: +el.dataset.dir })); render(); break;
        case 'reason': {
          const r = st.detail.replans.find(x => x.id === id);
          const v = prompt('Alasan perubahan jadwal:', r.reason || '');
          if (v && v.trim()) { setDetail(await call('PATCH', `/api/task-replans/${id}`, { reason: v.trim() })); render(); }
          break;
        }
      }
    } catch (err) { st.notify(err.message); }
  }

  async function onChange(e) {
    const el = e.target;
    if (dlg.contains(el)) {
      const form = el.form;
      if (form && form.dataset.form === 'task' && (el.name === 'start' || el.name === 'end') && form.end) {
        const di = form.querySelector('[data-pt=dur]'); if (di) di.textContent = wdCount(form.start.value, form.end.value);
      }
      return;
    }
    if (!st.root.contains(el)) return;
    const k = el.dataset.pt;
    if (k === 'status') { st.status = el.value; $('[data-pt=plist]').innerHTML = projectTable(); return; }
    if (k === 'showBL' || k === 'showDeps' || k === 'compact') { st[k] = el.checked; render(); return; }
    const f = el.dataset.f; if (!f) return;
    const t = task(+el.dataset.id); if (!t) return;
    try {
      if (f === 'progress' || f === 'msdone') {
        const progress = f === 'msdone' ? (el.checked ? 100 : 0) : Math.max(0, Math.min(100, +el.value || 0));
        setDetail(await call('PATCH', `/api/project-tasks/${t.id}`, { progress })); render(); return;
      }
      if (!el.value) { render(); return; }
      if (f === 'end_date' && el.value < t.start_date) { st.notify('Plan selesai tidak boleh sebelum plan mulai'); render(); return; }
      await changeDates(t, { [f]: el.value }, `${f === 'start_date' ? 'mulai' : 'selesai'} ${fmt(t[f])} → ${fmt(el.value)}`);
    } catch (err) { st.notify(err.message); render(); }
  }

  function onInput(e) {
    if (e.target.dataset && e.target.dataset.pt === 'q' && st.root.contains(e.target)) { st.q = e.target.value; $('[data-pt=plist]').innerHTML = projectTable(); }
  }
  function onSubmit(e) {
    const form = e.target; if (!dlg.contains(form)) return;
    if (form.dataset.form === 'task') { e.preventDefault(); saveTask(form); }
    if (form.dataset.form === 'project') { e.preventDefault(); saveProject(form); }
  }

  /* ---------- Drag & resize bar ---------- */
  let drag = null, tip;
  function onPointerDown(e) {
    const el = e.target.closest('[data-drag]'); if (!el || e.button !== 0 || !st.root.contains(el)) return;
    const bar = el.classList.contains('pt-handle') ? el.parentElement : el;
    drag = { t: task(+el.dataset.id), mode: el.dataset.drag, x0: e.clientX, bar, left0: bar.offsetLeft, w0: bar.offsetWidth, dd: 0, moved: false, pid: e.pointerId };
    bar.setPointerCapture(e.pointerId); e.preventDefault();
  }
  function onPointerMove(e) {
    if (!drag) return;
    const dx = e.clientX - drag.x0; if (Math.abs(dx) > 3) drag.moved = true; if (!drag.moved) return;
    const dw = st.geo.dw, dd = Math.round(dx / dw); drag.dd = dd;
    drag.bar.classList.add('dragging');
    let s = drag.t.start_date, en = drag.t.end_date;
    if (drag.mode === 'move') { drag.bar.style.left = drag.left0 + dd * dw + 'px'; s = addDays(s, dd); en = addDays(en, dd); }
    else { en = addDays(en, dd); if (en < s) en = s; drag.bar.style.width = Math.max(dw, drag.w0 + dd * dw) + 'px'; }
    tip.hidden = false; tip.style.left = e.clientX + 14 + 'px'; tip.style.top = e.clientY + 14 + 'px';
    tip.textContent = `${fmt(s)} → ${fmt(en)}${drag.t.kind === 'milestone' ? '' : ' · ' + wdCount(s, en) + ' hari kerja'}`;
  }
  function onPointerUp() {
    if (!drag) return; const d = drag; drag = null; tip.hidden = true;
    if (!d.moved) { openTask(d.t.id); return; }
    if (!d.dd) { render(); return; }
    const t = d.t;
    if (d.mode === 'move') {
      const s = nextWD(addDays(t.start_date, d.dd));
      changeDates(t, { start_date: s }, `geser ${fmt(t.start_date)} → ${fmt(s)}`);
    } else {
      let en = addDays(t.end_date, d.dd); if (en < t.start_date) en = t.start_date;
      while (isWE(en) && en > t.start_date) en = addDays(en, -1);
      changeDates(t, { end_date: en }, `selesai ${fmt(t.end_date)} → ${fmt(en)}`);
    }
  }

  /* ---------- API publik ---------- */
  window.ProjectTimeline = {
    init({ root, api, notify }) {
      if (st.root) return;
      st.root = root; st.api = api; if (notify) st.notify = notify;
      dlg = document.createElement('dialog'); dlg.className = 'pt-dlg'; document.body.appendChild(dlg);
      tip = document.createElement('div'); tip.className = 'pt-tip'; tip.hidden = true; document.body.appendChild(tip);
      document.addEventListener('click', onClick);
      document.addEventListener('change', onChange);
      document.addEventListener('input', onInput);
      document.addEventListener('submit', onSubmit);
      document.addEventListener('pointerdown', onPointerDown);
      document.addEventListener('pointermove', onPointerMove);
      document.addEventListener('pointerup', onPointerUp);
      loadPics();
    },
    route,
  };
})();
