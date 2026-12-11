(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const grantDlg = $('grant-dialog');
  const detailDlg = $('detail-dialog');
  let grantKey = '';
  let selected = {};
  let detailKey = '';

  const keyById = (id) => (window.API_KEYS || []).find((k) => k.id === id);
  const connById = (id) => DB_CONNS.find((c) => c.id === id);
  const connName = (id) => (connById(id) || {}).name || ('连接#' + id);

  function groups() {
    const map = new Map();
    DB_PERMS.forEach((p) => {
      if (!map.has(p.key_id)) map.set(p.key_id, []);
      map.get(p.key_id).push(p);
    });
    return [...map.entries()].map(([keyId, perms]) => ({ key: keyById(keyId) || { id: keyId, name: keyId, fp: '', status: '停用', type: '' }, perms }));
  }

  function filtered() {
    const q = $('q').value.trim().toLowerCase();
    const lv = $('lv').value;
    return groups().map((g) => {
      const keyHit = !q || g.key.name.toLowerCase().includes(q) || (g.key.fp || '').toLowerCase().includes(q);
      const perms = g.perms.filter((p) => (keyHit || connName(p.connection_id).toLowerCase().includes(q)) && (lv === 'all' || p.level === lv));
      return { key: g.key, perms };
    }).filter((g) => g.perms.length);
  }

  function render() {
    const rows = filtered();
    $('perm-count').textContent = '共 ' + DB_PERMS.length + ' 条授权 / ' + groups().length + ' 个 Key';
    $('perm-rows').innerHTML = rows.length ? rows.map((g) => {
      const badges = g.perms.map((p) => '<span class="ry-tag ry-tag--info">' + esc(connName(p.connection_id)) + ' · ' + esc(dbLevelText(p.level)) + '</span>').join(' ');
      const wl = DB_WHITELIST.filter((w) => w.key_id === g.key.id);
      const wlText = wl.length ? wl.map((w) => esc(w.cidr)).join('、') : '不限';
      return '<tr><td><b>' + esc(g.key.name) + '</b><div class="ry-code">' + esc(g.key.fp || '') + '</div></td><td>' + esc(g.key.type || '—') + '</td><td><span class="ry-tag ' + (g.key.status === '启用' ? 'ry-tag--ok' : 'ry-tag--muted') + '">' + esc(g.key.status || '—') + '</span></td><td>' + badges + '</td><td>' + wlText + '</td><td><button type="button" class="ry-btn ry-btn--sm" data-manage="' + esc(g.key.id) + '">管理</button></td></tr>';
    }).join('') : '<tr><td colspan="6" class="ry-hint">没有匹配的授权。点右上角，从 API Key 列表里选一把 Key，再勾选数据库连接。</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  }

  function paintGrant() {
    if (!grantKey) { $('grant-conns').innerHTML = '<p class="ry-hint">请先选择一把已启用的 Key。</p>'; return; }
    const q = $('conn-q').value.trim().toLowerCase();
    const owned = new Set(DB_PERMS.filter((p) => p.key_id === grantKey).map((p) => p.connection_id));
    const rows = DB_CONNS.filter((c) => !owned.has(c.id) && (!q || String(c.id) === q || c.name.toLowerCase().includes(q) || c.host.toLowerCase().includes(q) || c.database.toLowerCase().includes(q)));
    $('grant-conns').innerHTML = rows.length ? rows.map((c) => {
      const on = selected[c.id];
      return '<div style="border:1px solid var(--line);border-radius:8px;padding:10px;margin-bottom:8px"><label><input type="checkbox" data-conn="' + c.id + '"' + (on ? ' checked' : '') + '> <b>' + esc(c.name) + '</b> <span class="ry-hint">' + esc(c.host) + '/' + esc(c.database) + '</span></label>' +
        (on ? '<div style="margin:8px 0 0 22px"><label>只读 <input type="radio" name="lv-' + c.id + '" value="readonly"' + (on === 'readonly' ? ' checked' : '') + '></label> <label>读写 <input type="radio" name="lv-' + c.id + '" value="readwrite"' + (on === 'readwrite' ? ' checked' : '') + '></label> <label>DDL <input type="radio" name="lv-' + c.id + '" value="ddl"' + (on === 'ddl' ? ' checked' : '') + '></label></div>' : '') +
        '</div>';
    }).join('') : '<p class="ry-hint">' + (q ? '没有匹配的连接' : '所有连接都已授权给这把 Key') + '</p>';
  }

  function openGrant(keyId) {
    grantKey = keyId || '';
    selected = {};
    $('grant-key').innerHTML = '<option value="">选择 Key</option>' + (window.API_KEYS || []).filter((k) => k.status === '启用').map((k) =>
      '<option value="' + k.id + '">' + esc(k.name) + ' · ' + esc(k.fp) + ' · ' + esc(k.type) + '</option>'
    ).join('');
    $('grant-key').value = grantKey;
    $('conn-q').value = '';
    $('grant-out').textContent = grantKey ? '未勾选的连接不能访问。只读不能改数据和结构，读写不能改结构，DDL 才能建表改表。' : '先选 Key，再搜索连接。未授权的连接一律拒绝。';
    paintGrant();
    grantDlg.showModal();
  }

  function paintDetail() {
    const key = keyById(detailKey) || { name: detailKey, fp: '', status: '' };
    const perms = DB_PERMS.filter((p) => p.key_id === detailKey);
    $('detail-key').textContent = key.name + ' · ' + (key.fp || '') + ' · ' + (key.status || '');
    $('detail-list').innerHTML = perms.length ? perms.map((p) =>
      '<div style="display:flex;justify-content:space-between;gap:8px;align-items:center;border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin-bottom:8px"><div><b>' + esc(connName(p.connection_id)) + '</b></div><div><select class="ry-input" data-setlevel="' + p.id + '" data-demo-roles="平台管理员"><option value="readonly"' + (p.level === 'readonly' ? ' selected' : '') + '>只读</option><option value="readwrite"' + (p.level === 'readwrite' ? ' selected' : '') + '>读写</option><option value="ddl"' + (p.level === 'ddl' ? ' selected' : '') + '>DDL</option></select> <button type="button" class="ry-btn ry-btn--sm ry-btn--danger" data-rev="' + p.id + '" data-demo-roles="平台管理员">移除</button></div></div>'
    ).join('') : '<p class="ry-hint">这把 Key 还没有连接授权。未授权的库一律拒绝，没有默认连接。</p>';
    paintWl();
  }

  function validCidr(value) {
    const v = value.trim();
    if (!v || v === '0.0.0.0/0' || v === '::/0') return false;
    const m = v.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?:\/(\d{1,2}))?$/);
    if (!m) return false;
    if ([m[1], m[2], m[3], m[4]].some((n) => Number(n) > 255)) return false;
    return m[5] === undefined || Number(m[5]) <= 32;
  }

  function paintWl() {
    const rows = DB_WHITELIST.filter((w) => w.key_id === detailKey);
    $('wl-list').innerHTML = rows.length ? rows.map((w) =>
      '<div style="display:flex;justify-content:space-between;gap:8px;padding:6px 0;border-bottom:1px solid var(--line)"><span><b class="ry-code">' + esc(w.cidr) + '</b> ' + esc(w.description || '') + '</span><button type="button" class="ry-btn ry-btn--sm ry-btn--danger" data-wl="' + w.id + '" data-demo-roles="平台管理员">删除</button></div>'
    ).join('') : '<p class="ry-hint">未设置。本服务不额外限制来源，仍要满足 Key 上的来源 IP。</p>';
    $('wl-out').textContent = '';
  }

  $('perm-add').addEventListener('click', () => openGrant(''));
  $('q').addEventListener('input', render);
  $('lv').addEventListener('change', render);
  $('perm-rows').addEventListener('click', (event) => {
    const btn = event.target.closest('button');
    if (!btn || !btn.dataset.manage) return;
    detailKey = btn.dataset.manage;
    paintDetail();
    detailDlg.showModal();
  });
  $('grant-key').addEventListener('change', () => { grantKey = $('grant-key').value; selected = {}; paintGrant(); });
  $('conn-q').addEventListener('input', paintGrant);
  $('grant-conns').addEventListener('change', (event) => {
    const box = event.target.closest('[data-conn]');
    if (box && box.type === 'checkbox') {
      if (box.checked) selected[box.dataset.conn] = 'readonly';
      else delete selected[box.dataset.conn];
      paintGrant();
      return;
    }
    const radio = event.target.closest('input[type="radio"]');
    if (radio) selected[radio.name.slice(3)] = radio.value;
  });
  $('grant-save').addEventListener('click', () => {
    if (!grantKey) { $('grant-out').textContent = '请先选择一把已启用的 Key。'; return; }
    const ids = Object.keys(selected);
    if (!ids.length) { $('grant-out').textContent = '请勾选至少一个连接。'; return; }
    ids.forEach((id) => {
      DB_PERMS.push({ id: 'dp' + Date.now() + id, key_id: grantKey, connection_id: Number(id), level: selected[id], created_at: new Date().toISOString().slice(0, 19).replace('T', ' ') });
    });
    saveDb();
    grantDlg.close();
    render();
  });
  $('detail-grant').addEventListener('click', () => { detailDlg.close(); openGrant(detailKey); });
  $('detail-list').addEventListener('click', (event) => {
    const btn = event.target.closest('button');
    if (!btn || !btn.dataset.rev) return;
    const left = DB_PERMS.filter((p) => p.id !== btn.dataset.rev);
    DB_PERMS.splice(0, DB_PERMS.length, ...left);
    saveDb();
    paintDetail();
    render();
  });
  $('detail-list').addEventListener('change', (event) => {
    const sel = event.target.closest('[data-setlevel]');
    if (!sel) return;
    const perm = DB_PERMS.find((p) => p.id === sel.dataset.setlevel);
    if (!perm) return;
    perm.level = sel.value;
    saveDb();
    render();
  });
  $('wl-add').addEventListener('click', () => {
    if (!detailKey) return;
    const cidr = $('wl-cidr').value.trim();
    if (!validCidr(cidr)) { $('wl-out').textContent = '白名单被拒绝：填写单个 IPv4 或网段，不要填 0.0.0.0/0。不限制就不要添加。'; return; }
    if (DB_WHITELIST.some((w) => w.key_id === detailKey && w.cidr === cidr)) { $('wl-out').textContent = '这条网段已经在白名单里。'; return; }
    DB_WHITELIST.push({ id: 'dw' + Date.now(), key_id: detailKey, cidr, description: $('wl-desc').value.trim() });
    saveDb();
    $('wl-cidr').value = '';
    $('wl-desc').value = '';
    paintWl();
    render();
  });
  $('wl-list').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-wl]');
    if (!btn) return;
    const left = DB_WHITELIST.filter((w) => w.id !== btn.dataset.wl);
    DB_WHITELIST.splice(0, DB_WHITELIST.length, ...left);
    saveDb();
    paintWl();
    render();
  });
  render();
})();
