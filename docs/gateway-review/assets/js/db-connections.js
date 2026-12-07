(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const dlg = $('conn-dialog');
  const del = $('conn-delete');
  let editing = null;
  let removing = null;
  let sort = 'id_asc';

  function filtered() {
    const q = $('q').value.trim().toLowerCase();
    const rows = DB_CONNS.filter((c) => !q || String(c.id) === q || c.name.toLowerCase().includes(q) || c.host.toLowerCase().includes(q) || c.database.toLowerCase().includes(q) || (c.description || '').toLowerCase().includes(q));
    rows.sort((a, b) => sort === 'id_asc' ? a.id - b.id : b.id - a.id);
    return rows;
  }

  function render() {
    const rows = filtered();
    const slice = rows;
    $('conn-count').textContent = '共 ' + rows.length + ' 条';
    $('id-sort').textContent = sort === 'id_asc' ? 'ID ↑' : 'ID ↓';
    $('conn-rows').innerHTML = slice.length ? slice.map((c) =>
      '<tr><td class="ry-code">' + c.id + '</td><td class="ry-cellname">' + esc(c.name) + '</td><td><span class="ry-tag ry-tag--info">' + esc(c.db_type) + '</span></td><td class="ry-code">' + esc(c.host) + '</td><td>' + c.port + '</td><td class="ry-code">' + esc(c.database) + '</td><td>' + esc(c.username) + '</td><td class="ry-hint">已加密</td><td>' + esc(c.description || '—') + '</td><td>' + esc(c.created_at) + '</td><td><button type="button" class="ry-btn ry-btn--sm" data-test="' + c.id + '" data-demo-roles="平台管理员">测试</button> <button type="button" class="ry-btn ry-btn--sm" data-edit="' + c.id + '" data-demo-roles="平台管理员">编辑</button> <button type="button" class="ry-btn ry-btn--sm ry-btn--danger" data-del="' + c.id + '" data-demo-roles="平台管理员">删除</button></td></tr>'
    ).join('') : '<tr><td colspan="11" class="ry-hint">暂无连接配置</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
    document.dispatchEvent(new CustomEvent('demo-role-changed', { detail: { role: sessionStorage.getItem('gateway-demo-role') || '平台管理员', loggedIn: sessionStorage.getItem('gateway-demo-logged-out') !== '1' } }));
  }

  function syncPort(force) {
    const port = DB_PORTS[$('f-type').value];
    if (force || !$('f-port').value) $('f-port').value = port;
  }

  function openForm(conn) {
    editing = conn;
    $('dlg-title').textContent = conn ? '编辑数据库连接' : '添加数据库连接';
    $('f-name').value = conn ? conn.name : '';
    $('f-host').value = conn ? conn.host : '';
    $('f-port').value = conn ? conn.port : 3306;
    $('f-type').value = conn ? conn.db_type : 'mysql';
    $('f-db').value = conn ? conn.database : '';
    $('f-user').value = conn ? conn.username : '';
    $('f-pass').value = '';
    $('f-pass').placeholder = conn ? '留空表示不修改密码' : '';
    $('f-desc').value = conn ? (conn.description || '') : '';
    $('conn-out').textContent = '';
    $('test-out').textContent = '';
    dlg.showModal();
  }

  function testForm() {
    if (!$('f-host').value.trim() || !$('f-port').value || !$('f-db').value.trim() || !$('f-user').value.trim()) {
      $('test-out').textContent = '连接测试失败：主机、端口、数据库名、用户名都要填。';
      return false;
    }
    if (!editing && !$('f-pass').value) {
      $('test-out').textContent = '连接测试失败：新建连接要填写密码。';
      return false;
    }
    $('test-out').textContent = '连接测试成功。';
    return true;
  }

  $('conn-add').addEventListener('click', () => openForm(null));
  $('q').addEventListener('input', () => render());
  $('id-sort').addEventListener('click', () => { sort = sort === 'id_asc' ? 'id_desc' : 'id_asc'; render(); });
  $('f-type').addEventListener('change', () => syncPort(true));
  $('conn-test').addEventListener('click', testForm);
  $('conn-rows').addEventListener('click', (event) => {
    const btn = event.target.closest('button');
    if (!btn) return;
    const conn = DB_CONNS.find((c) => String(c.id) === (btn.dataset.edit || btn.dataset.del || btn.dataset.test));
    if (btn.dataset.edit) openForm(conn);
    if (btn.dataset.test && conn) $('list-out').textContent = '「' + conn.name + '」连接测试成功。';
    if (btn.dataset.del && conn) {
      removing = conn;
      const n = DB_PERMS.filter((p) => p.connection_id === conn.id).length;
      $('del-body').innerHTML = '<p><b>' + esc(conn.name) + '</b></p><p class="ry-hint">ID ' + conn.id + ' · ' + esc(conn.db_type) + ' · ' + esc(conn.host) + ':' + conn.port + ' / ' + esc(conn.database) + '</p><ul><li>删除这条连接配置</li><li>删除 Key 上对它的授权 ' + n + ' 条</li><li>应用调用日志里已有的记录保留，只解除和本连接的关联</li></ul>';
      del.showModal();
    }
  });
  $('conn-save').addEventListener('click', () => {
    const name = $('f-name').value.trim();
    const host = $('f-host').value.trim();
    const database = $('f-db').value.trim();
    const username = $('f-user').value.trim();
    const port = Number($('f-port').value);
    if (!name || !host || !database || !username || !port) { $('conn-out').textContent = '保存被拒绝：名称、主机、端口、数据库名、用户名必填。'; return; }
    if (!editing && !$('f-pass').value) { $('conn-out').textContent = '保存被拒绝：新建连接要填写密码。密码只加密保存，列表不回显。'; return; }
    if (DB_CONNS.some((c) => c.name === name && c !== editing)) { $('conn-out').textContent = '保存被拒绝：连接名称已存在。'; return; }
    const next = { name, host, port, db_type: $('f-type').value, database, username, description: $('f-desc').value.trim() };
    if (editing) Object.assign(editing, next);
    else {
      const id = DB_CONNS.reduce((m, c) => Math.max(m, c.id), 0) + 1;
      const now = new Date();
      const pad = (n) => String(n).padStart(2, '0');
      DB_CONNS.push(Object.assign({ id, created_at: now.getFullYear() + '-' + pad(now.getMonth() + 1) + '-' + pad(now.getDate()) + ' ' + pad(now.getHours()) + ':' + pad(now.getMinutes()) + ':' + pad(now.getSeconds()) }, next));
    }
    saveDb();
    dlg.close();
    render();
  });
  $('conn-del-ok').addEventListener('click', () => {
    if (!removing) return;
    const id = removing.id;
    const left = DB_CONNS.filter((c) => c.id !== id);
    DB_CONNS.splice(0, DB_CONNS.length, ...left);
    const perms = DB_PERMS.filter((p) => p.connection_id !== id);
    DB_PERMS.splice(0, DB_PERMS.length, ...perms);
    saveDb();
    removing = null;
    del.close();
    $('list-out').textContent = '连接已删除。应用调用日志中的历史记录仍保留。';
    render();
  });
  render();
})();
