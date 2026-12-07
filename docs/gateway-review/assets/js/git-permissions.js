(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const grantDlg = $('grant-dialog');
  const detailDlg = $('detail-dialog');
  const editDlg = $('edit-dialog');
  let grantKey = '';
  let selected = {};
  let detailKey = '';
  let editing = null;

  const keyById = (id) => (window.API_KEYS || []).find((k) => k.id === id);
  const repoById = (id) => GIT_REPOS.find((r) => r.id === id);
  const repoName = (id) => (repoById(id) || {}).name || id;

  function groups() {
    const map = new Map();
    GIT_PERMS.forEach((p) => {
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
      const perms = g.perms.filter((p) => (keyHit || repoName(p.repo_id).toLowerCase().includes(q)) && (lv === 'all' || p.access_level === lv));
      return { key: g.key, perms };
    }).filter((g) => g.perms.length);
  }

  function render() {
    const rows = filtered();
    $('perm-count').textContent = '共 ' + GIT_PERMS.length + ' 条授权 / ' + groups().length + ' 个 Key';
    $('perm-rows').innerHTML = rows.length ? rows.map((g) => {
      const badges = g.perms.slice(0, 4).map((p) => '<span class="ry-tag ry-tag--info">' + esc(repoName(p.repo_id)) + '</span>').join(' ');
      const more = g.perms.length > 4 ? ' <span class="ry-tag ry-tag--muted">+' + (g.perms.length - 4) + '</span>' : '';
      const latest = g.perms.map((p) => p.created_at).sort().slice(-1)[0] || '';
      const wl = GIT_WHITELIST.filter((w) => w.key_id === g.key.id);
      const wlText = wl.length ? wl.map((w) => esc(w.cidr)).join('、') : '不限';
      return '<tr><td><b>' + esc(g.key.name) + '</b><div class="ry-code">' + esc(g.key.fp || '') + '</div></td><td>' + esc(g.key.type || '—') + '</td><td><span class="ry-tag ' + (g.key.status === '启用' ? 'ry-tag--ok' : 'ry-tag--muted') + '">' + esc(g.key.status || '—') + '</span></td><td>' + badges + more + ' <span class="ry-hint">共 ' + g.perms.length + ' 个</span></td><td>' + wlText + '</td><td>' + esc(latest) + '</td><td><button type="button" class="ry-btn ry-btn--sm" data-manage="' + esc(g.key.id) + '">管理</button></td></tr>';
    }).join('') : '<tr><td colspan="7" class="ry-hint">没有匹配的授权。点右上角，从 API Key 列表里选一把 Key 授权仓库。</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  }

  function keyOptions() {
    return '<option value="">选择 Key</option>' + (window.API_KEYS || []).filter((k) => k.status === '启用').map((k) =>
      '<option value="' + k.id + '">' + esc(k.name) + ' · ' + esc(k.fp) + ' · ' + esc(k.type) + '</option>'
    ).join('');
  }

  function paintGrantRepos() {
    if (!grantKey) { $('grant-repos').innerHTML = '<p class="ry-hint">请先选择一把已启用的 Key。</p>'; return; }
    const q = $('repo-q').value.trim().toLowerCase();
    const owned = new Set(GIT_PERMS.filter((p) => p.key_id === grantKey).map((p) => p.repo_id));
    const repos = GIT_REPOS.filter((r) => r.enabled && !owned.has(r.id) && (!q || r.name.toLowerCase().includes(q) || r.url.toLowerCase().includes(q)));
    $('grant-repos').innerHTML = repos.length ? repos.map((r) => {
      const on = selected[r.id];
      return '<div style="border:1px solid var(--line);border-radius:8px;padding:10px;margin-bottom:8px"><label><input type="checkbox" data-repo="' + r.id + '"' + (on ? ' checked' : '') + '> <b>' + esc(r.name) + '</b> <span class="ry-code">' + esc(r.url) + '</span></label>' +
        (on ? '<div style="margin:8px 0 0 22px"><label>只读 <input type="radio" name="lv-' + r.id + '" value="read_only"' + (on.access_level === 'read_only' ? ' checked' : '') + '></label> <label>读写 <input type="radio" name="lv-' + r.id + '" value="read_write"' + (on.access_level === 'read_write' ? ' checked' : '') + '></label> <label>DDL <input type="radio" name="lv-' + r.id + '" value="ddl"' + (on.access_level === 'ddl' ? ' checked' : '') + '></label><div class="ry-filter__row" style="margin-top:8px"><label class="ry-field">分支白名单<input class="ry-input" data-branch="' + r.id + '" value="' + esc(on.branch_pattern) + '" placeholder=".*"></label><label class="ry-field">路径白名单<input class="ry-input" data-path="' + r.id + '" value="' + esc(on.path_pattern) + '" placeholder=".*"></label></div></div>' : '') +
        '</div>';
    }).join('') : '<p class="ry-hint">没有可授权的启用仓库。</p>';
  }

  function openGrant(keyId) {
    grantKey = keyId || '';
    selected = {};
    $('grant-key').innerHTML = keyOptions();
    $('grant-key').value = grantKey;
    $('repo-q').value = '';
    $('grant-out').textContent = grantKey ? '' : 'Key 来自「API Key 管理」，这里不新建 Key。';
    paintGrantRepos();
    grantDlg.showModal();
  }

  function paintDetail() {
    const key = keyById(detailKey) || { name: detailKey, fp: '', status: '' };
    const perms = GIT_PERMS.filter((p) => p.key_id === detailKey);
    $('detail-key').textContent = key.name + ' · ' + (key.fp || '') + ' · ' + (key.status || '');
    $('detail-list').innerHTML = perms.length ? perms.map((p) =>
      '<div style="display:flex;justify-content:space-between;gap:8px;border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin-bottom:8px"><div><b>' + esc(repoName(p.repo_id)) + '</b> <span class="ry-tag ry-tag--info">' + esc(gitLevelText(p.access_level)) + '</span><div class="ry-hint">分支 ' + esc(p.branch_pattern) + ' · 路径 ' + esc(p.path_pattern) + '</div></div><div><button type="button" class="ry-btn ry-btn--sm" data-editp="' + p.id + '" data-demo-roles="平台管理员">编辑</button> <button type="button" class="ry-btn ry-btn--sm ry-btn--danger" data-rev="' + p.id + '" data-demo-roles="平台管理员">移除</button></div></div>'
    ).join('') : '<p class="ry-hint">这把 Key 还没有仓库授权。未授权的仓库一律拒绝。</p>';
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
    const rows = GIT_WHITELIST.filter((w) => w.key_id === detailKey);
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
  $('grant-key').addEventListener('change', () => { grantKey = $('grant-key').value; selected = {}; paintGrantRepos(); });
  $('repo-q').addEventListener('input', paintGrantRepos);
  $('grant-repos').addEventListener('change', (event) => {
    const box = event.target.closest('[data-repo]');
    if (box && box.type === 'checkbox') {
      if (box.checked) selected[box.dataset.repo] = { access_level: 'read_only', branch_pattern: '.*', path_pattern: '.*' };
      else delete selected[box.dataset.repo];
      paintGrantRepos();
      return;
    }
    const radio = event.target.closest('input[type="radio"]');
    if (radio) {
      const id = radio.name.slice(3);
      if (selected[id]) selected[id].access_level = radio.value;
    }
  });
  $('grant-repos').addEventListener('input', (event) => {
    const branch = event.target.dataset.branch;
    const path = event.target.dataset.path;
    if (branch && selected[branch]) selected[branch].branch_pattern = event.target.value;
    if (path && selected[path]) selected[path].path_pattern = event.target.value;
  });
  $('grant-save').addEventListener('click', () => {
    if (!grantKey) { $('grant-out').textContent = '请先选择一把已启用的 Key。'; return; }
    const ids = Object.keys(selected);
    if (!ids.length) { $('grant-out').textContent = '请勾选至少一个仓库。'; return; }
    ids.forEach((repoId) => {
      GIT_PERMS.push({ id: 'gp' + Date.now() + repoId, key_id: grantKey, repo_id: repoId, access_level: selected[repoId].access_level, branch_pattern: selected[repoId].branch_pattern || '.*', path_pattern: selected[repoId].path_pattern || '.*', created_at: new Date().toISOString().slice(0, 19).replace('T', ' ') });
    });
    saveGit();
    grantDlg.close();
    render();
  });
  $('detail-grant').addEventListener('click', () => { detailDlg.close(); openGrant(detailKey); });
  $('detail-list').addEventListener('click', (event) => {
    const btn = event.target.closest('button');
    if (!btn) return;
    if (btn.dataset.rev) {
      const left = GIT_PERMS.filter((p) => p.id !== btn.dataset.rev);
      GIT_PERMS.splice(0, GIT_PERMS.length, ...left);
      saveGit();
      paintDetail();
      render();
    }
    if (btn.dataset.editp) {
      editing = GIT_PERMS.find((p) => p.id === btn.dataset.editp);
      if (!editing) return;
      $('edit-title').textContent = (keyById(editing.key_id) || {}).name + ' → ' + repoName(editing.repo_id);
      $('e-level').value = editing.access_level;
      $('e-branch').value = editing.branch_pattern;
      $('e-path').value = editing.path_pattern;
      editDlg.showModal();
    }
  });
  $('edit-save').addEventListener('click', () => {
    if (!editing) return;
    editing.access_level = $('e-level').value;
    editing.branch_pattern = $('e-branch').value.trim() || '.*';
    editing.path_pattern = $('e-path').value.trim() || '.*';
    saveGit();
    editDlg.close();
    paintDetail();
    render();
  });
  $('wl-add').addEventListener('click', () => {
    if (!detailKey) return;
    const cidr = $('wl-cidr').value.trim();
    if (!validCidr(cidr)) { $('wl-out').textContent = '白名单被拒绝：填写单个 IPv4 或网段，不要填 0.0.0.0/0。不限制就不要添加。'; return; }
    if (GIT_WHITELIST.some((w) => w.key_id === detailKey && w.cidr === cidr)) { $('wl-out').textContent = '这条网段已经在白名单里。'; return; }
    GIT_WHITELIST.push({ id: 'gw' + Date.now(), key_id: detailKey, cidr, description: $('wl-desc').value.trim() });
    saveGit();
    $('wl-cidr').value = '';
    $('wl-desc').value = '';
    paintWl();
    render();
  });
  $('wl-list').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-wl]');
    if (!btn) return;
    const left = GIT_WHITELIST.filter((w) => w.id !== btn.dataset.wl);
    GIT_WHITELIST.splice(0, GIT_WHITELIST.length, ...left);
    saveGit();
    paintWl();
    render();
  });
  render();
})();
