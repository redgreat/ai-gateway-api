(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const dlg = $('repo-dialog');
  const del = $('repo-delete');
  let editing = null;
  let removing = null;

  function filtered() {
    const q = $('q').value.trim().toLowerCase();
    const st = $('st').value;
    return GIT_REPOS.filter((r) => {
      const hit = !q || r.name.toLowerCase().includes(q) || r.url.toLowerCase().includes(q) || (r.description || '').toLowerCase().includes(q);
      const ok = st === 'all' || (st === 'enabled' ? r.enabled : !r.enabled);
      return hit && ok;
    });
  }

  function render() {
    const rows = filtered();
    $('repo-count').textContent = '共 ' + rows.length + ' 个';
    $('repo-rows').innerHTML = rows.length ? rows.map((r) => {
      const write = '<span class="ry-tag ' + (r.allow_write ? 'ry-tag--warn' : 'ry-tag--muted') + '">写 ' + (r.allow_write ? '✓' : '✗') + '</span> ';
      const push = '<span class="ry-tag ' + (r.allow_push ? 'ry-tag--bad' : 'ry-tag--muted') + '">推 ' + (r.allow_push ? '✓' : '✗') + '</span>';
      const account = r.git_user ? esc(r.git_user) : '<span class="ry-hint">未填</span>';
      const secret = '<span class="ry-tag ' + (r.has_password ? 'ry-tag--ok' : 'ry-tag--muted') + '">' + (r.has_password ? '已设置' : '无') + '</span>';
      return '<tr><td class="ry-cellname">' + esc(r.name) + '</td><td class="ry-code">' + esc(r.url) + '</td><td><span class="ry-tag ry-tag--muted">' + esc(r.main_branch) + '</span></td><td>' + account + '</td><td>' + secret + '</td><td>' + write + push + '</td><td><span class="ry-tag ' + (r.enabled ? 'ry-tag--ok' : 'ry-tag--muted') + '">' + (r.enabled ? '启用' : '停用') + '</span></td><td>' + esc(r.last_fetched_at || '从未拉取') + '</td><td><button type="button" class="ry-btn ry-btn--sm" data-fetch="' + r.id + '" data-demo-roles="平台管理员">拉取</button> <button type="button" class="ry-btn ry-btn--sm" data-edit="' + r.id + '" data-demo-roles="平台管理员">编辑</button> <button type="button" class="ry-btn ry-btn--sm ry-btn--danger" data-del="' + r.id + '" data-demo-roles="平台管理员">删除</button></td></tr>';
    }).join('') : '<tr><td colspan="9" class="ry-hint">没有匹配的仓库</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
    document.dispatchEvent(new CustomEvent('demo-role-changed', { detail: { role: sessionStorage.getItem('gateway-demo-role') || '平台管理员', loggedIn: sessionStorage.getItem('gateway-demo-logged-out') !== '1' } }));
  }

  function openForm(repo) {
    editing = repo;
    $('dlg-title').textContent = repo ? '编辑仓库' : '添加仓库';
    $('f-name').value = repo ? repo.name : '';
    $('f-url').value = repo ? repo.url : '';
    $('f-branch').value = repo ? repo.main_branch : 'main';
    $('f-user').value = repo ? (repo.git_user || '') : '';
    $('f-pass').value = '';
    $('f-desc').value = repo ? (repo.description || '') : '';
    $('f-enabled').checked = repo ? repo.enabled : true;
    $('f-write').checked = repo ? repo.allow_write : false;
    $('f-push').checked = repo ? repo.allow_push : false;
    $('repo-out').textContent = repo ? '密码留空表示不修改。列表不回显密码。' : '';
    dlg.showModal();
  }

  $('repo-add').addEventListener('click', () => openForm(null));
  $('q').addEventListener('input', () => render());
  $('st').addEventListener('change', () => render());
  $('repo-rows').addEventListener('click', (event) => {
    const btn = event.target.closest('button');
    if (!btn) return;
    if (btn.dataset.edit) openForm(GIT_REPOS.find((r) => r.id === btn.dataset.edit));
    if (btn.dataset.del) {
      removing = GIT_REPOS.find((r) => r.id === btn.dataset.del);
      $('del-name').textContent = removing ? removing.name : '';
      del.showModal();
    }
    if (btn.dataset.fetch) {
      const repo = GIT_REPOS.find((r) => r.id === btn.dataset.fetch);
      if (!repo || !repo.enabled) { $('list-out').textContent = '停用仓库不能拉取。'; return; }
      btn.disabled = true;
      btn.textContent = '拉取中';
      setTimeout(() => {
        const now = new Date();
        const pad = (n) => String(n).padStart(2, '0');
        repo.last_fetched_at = now.getFullYear() + '-' + pad(now.getMonth() + 1) + '-' + pad(now.getDate()) + ' ' + pad(now.getHours()) + ':' + pad(now.getMinutes()) + ':' + pad(now.getSeconds());
        saveGit();
        $('list-out').textContent = '「' + repo.name + '」已拉取到本地缓存。调用记录记在「应用调用日志」，本页不另做审计日志。';
        render();
      }, 600);
    }
  });
  $('repo-save').addEventListener('click', () => {
    const name = $('f-name').value.trim();
    const url = $('f-url').value.trim();
    if (!name || !url) { $('repo-out').textContent = '保存被拒绝：名称和 Clone URL 必填。'; return; }
    if (GIT_REPOS.some((r) => r.name === name && r !== editing)) { $('repo-out').textContent = '保存被拒绝：仓库名称已存在。'; return; }
    const gitUser = $('f-user').value.trim();
    const password = $('f-pass').value;
    if (gitUser && !password && !(editing && editing.has_password)) { $('repo-out').textContent = '保存被拒绝：填了 Git 账号就要填密码。公开仓库两项都留空。'; return; }
    if (!gitUser && password) { $('repo-out').textContent = '保存被拒绝：填了密码就要填 Git 账号。'; return; }
    const next = {
      name, url,
      main_branch: $('f-branch').value.trim() || 'main',
      git_user: gitUser,
      has_password: Boolean(password || (editing && editing.has_password && gitUser)),
      description: $('f-desc').value.trim(),
      enabled: $('f-enabled').checked,
      allow_write: $('f-write').checked,
      allow_push: $('f-push').checked
    };
    if (editing) Object.assign(editing, next);
    else GIT_REPOS.unshift(Object.assign({ id: 'r' + Date.now(), last_fetched_at: '' }, next));
    saveGit();
    dlg.close();
    render();
  });
  $('repo-del-ok').addEventListener('click', () => {
    if (!removing) return;
    const id = removing.id;
    const left = GIT_REPOS.filter((r) => r.id !== id);
    GIT_REPOS.splice(0, GIT_REPOS.length, ...left);
    const perms = GIT_PERMS.filter((p) => p.repo_id !== id);
    GIT_PERMS.splice(0, GIT_PERMS.length, ...perms);
    saveGit();
    removing = null;
    del.close();
    render();
  });
  render();
})();
