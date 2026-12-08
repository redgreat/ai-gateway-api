(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const dlg = $('mcp-dialog');
  const toolsDlg = $('tools-dialog');
  const del = $('mcp-delete');
  let editing = null;
  let toolsMcp = null;
  let removing = null;

  function healthTag(h) {
    if (h === 'ok') return '<span class="ry-tag ry-tag--ok">正常</span>';
    if (h === 'down') return '<span class="ry-tag ry-tag--danger">异常</span>';
    return '<span class="ry-tag ry-tag--warn">未知</span>';
  }
  function statusTag(s) {
    return s === 'enabled' ? '<span class="ry-tag ry-tag--ok">启用</span>' : '<span class="ry-tag ry-tag--warn">停用</span>';
  }

  function filtered() {
    const q = $('q').value.trim().toLowerCase();
    const st = $('st').value;
    return BIZ_MCPS.filter((m) => {
      if (st !== 'all' && m.status !== st) return false;
      if (!q) return true;
      return [m.name, m.code, m.endpoint, m.upstream_base].join(' ').toLowerCase().includes(q);
    });
  }

  function render() {
    const rows = filtered();
    $('mcp-count').textContent = '共 ' + rows.length + ' 条';
    $('mcp-rows').innerHTML = rows.length ? rows.map((m) => {
      const pub = bizPublishedCount(m.id);
      const total = bizToolsOf(m.id).length;
      return '<tr><td class="ry-cellname">' + esc(m.name) + '</td><td class="ry-code">' + esc(m.code) + '</td><td class="ry-code">' + esc(m.endpoint) + '</td><td class="ry-code">' + esc(m.version) + '</td><td class="ry-code">' + esc(m.upstream_base) + '</td><td>' + pub + ' / ' + total + '</td><td>' + healthTag(m.health) + '</td><td>' + statusTag(m.status) + '</td><td>' +
        '<button type="button" class="ry-btn ry-btn--sm" data-tools="' + m.id + '" data-demo-roles="平台管理员">配置工具</button> ' +
        '<button type="button" class="ry-btn ry-btn--sm" data-edit="' + m.id + '" data-demo-roles="平台管理员">编辑</button> ' +
        '<button type="button" class="ry-btn ry-btn--sm" data-ping="' + m.id + '" data-demo-roles="平台管理员">探测</button> ' +
        '<button type="button" class="ry-btn ry-btn--sm ry-btn--danger" data-del="' + m.id + '" data-demo-roles="平台管理员">删除</button></td></tr>';
    }).join('') : '<tr><td colspan="9" class="ry-hint">暂无业务系统 MCP</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
    document.dispatchEvent(new CustomEvent('demo-role-changed', { detail: { role: sessionStorage.getItem('gateway-demo-role') || '平台管理员', loggedIn: sessionStorage.getItem('gateway-demo-logged-out') !== '1' } }));
  }

  function openForm(mcp) {
    editing = mcp;
    $('dlg-title').textContent = mcp ? '编辑 MCP' : '接入 MCP';
    $('f-name').value = mcp ? mcp.name : '';
    $('f-code').value = mcp ? mcp.code : '';
    $('f-code').disabled = !!mcp;
    $('f-endpoint').value = mcp ? mcp.endpoint : '';
    $('f-image').value = mcp ? mcp.image : 'registry.example.com/ai-gateway/biz-api-mcp:1.2.0';
    $('f-upstream').value = mcp ? mcp.upstream_base : '';
    $('f-swagger').value = mcp ? mcp.swagger_url : '';
    $('f-auth').value = mcp ? mcp.auth_mode : 'appKey';
    $('f-secret').value = '';
    $('f-secret').placeholder = mcp ? '留空表示不修改凭证' : '上游 appKey 或服务账号密钥';
    $('f-enabled').checked = mcp ? mcp.status === 'enabled' : true;
    $('mcp-out').textContent = '';
    dlg.showModal();
  }

  function openTools(mcp) {
    toolsMcp = mcp;
    $('tools-title').textContent = '接入工具 · ' + mcp.name;
    $('tools-meta').textContent = 'Swagger：' + (mcp.swagger_url || '未配置') + '　·　上游：' + mcp.upstream_base;
    $('tools-scan-out').textContent = '';
    renderTools();
    toolsDlg.showModal();
  }

  function renderTools() {
    const tools = bizToolsOf(toolsMcp.id);
    $('tools-rows').innerHTML = tools.length ? tools.map((t) =>
      '<tr data-tid="' + t.id + '"><td><input type="checkbox" data-pub' + (t.published ? ' checked' : '') + '></td><td class="ry-code">' + esc(t.name) + '</td><td>' + esc(t.method) + '</td><td class="ry-code">' + esc(t.path) + '</td><td><select data-level><option value="read"' + (t.level === 'read' ? ' selected' : '') + '>只读</option><option value="write"' + (t.level === 'write' ? ' selected' : '') + '>写入</option></select></td><td>' + esc(t.desc || '') + '</td></tr>'
    ).join('') : '<tr><td colspan="6" class="ry-hint">还没有工具。先扫描 Swagger，再勾选发布。</td></tr>';
  }

  $('mcp-add').addEventListener('click', () => openForm(null));
  $('q').addEventListener('input', render);
  $('st').addEventListener('change', render);

  $('mcp-rows').addEventListener('click', (event) => {
    const btn = event.target.closest('button');
    if (!btn) return;
    const id = btn.dataset.tools || btn.dataset.edit || btn.dataset.del || btn.dataset.ping;
    const mcp = bizMcpById(id);
    if (!mcp) return;
    if (btn.dataset.edit) openForm(mcp);
    if (btn.dataset.tools) openTools(mcp);
    if (btn.dataset.ping) {
      mcp.health = 'ok';
      saveBizMcp();
      $('list-out').textContent = '「' + mcp.name + '」端点探测成功，tools/list 可访问。';
      render();
    }
    if (btn.dataset.del) {
      removing = mcp;
      const n = BIZ_PERMS.filter((p) => p.mcp_id === mcp.id).length;
      const t = bizToolsOf(mcp.id).length;
      $('del-body').innerHTML = '<p>确定删除「<b>' + esc(mcp.name) + '</b>」？</p><ul><li>删除接入配置与 ' + t + ' 个工具</li><li>删除 Key 授权 ' + n + ' 条</li><li>不删除插件镜像与已有调用日志</li></ul>';
      del.showModal();
    }
  });

  $('mcp-save').addEventListener('click', () => {
    const name = $('f-name').value.trim();
    const code = $('f-code').value.trim();
    const endpoint = $('f-endpoint').value.trim();
    const upstream = $('f-upstream').value.trim();
    if (!name || !code || !endpoint || !upstream) {
      $('mcp-out').textContent = '名称、编码、端点、上游 Base URL 都要填。';
      return;
    }
    if (!editing && BIZ_MCPS.some((m) => m.code === code)) {
      $('mcp-out').textContent = '编码已存在。';
      return;
    }
    if (!editing && !$('f-secret').value) {
      $('mcp-out').textContent = '新建必须填写上游凭证。';
      return;
    }
    const image = $('f-image').value.trim() || 'registry.example.com/ai-gateway/biz-api-mcp:1.2.0';
    const version = (image.split(':').pop() || 'latest');
    if (editing) {
      Object.assign(editing, {
        name, endpoint, image, version,
        upstream_base: upstream,
        swagger_url: $('f-swagger').value.trim(),
        auth_mode: $('f-auth').value,
        app_key_set: $('f-secret').value ? true : editing.app_key_set,
        status: $('f-enabled').checked ? 'enabled' : 'disabled',
        updated_at: new Date().toISOString().slice(0, 16).replace('T', ' ')
      });
    } else {
      BIZ_MCPS.push({
        id: 'bm' + Date.now(),
        name, code, endpoint, image, version,
        upstream_base: upstream,
        swagger_url: $('f-swagger').value.trim(),
        auth_mode: $('f-auth').value,
        app_key_set: true,
        status: $('f-enabled').checked ? 'enabled' : 'disabled',
        health: 'unknown',
        updated_at: new Date().toISOString().slice(0, 16).replace('T', ' ')
      });
    }
    saveBizMcp();
    dlg.close();
    render();
  });

  $('tools-scan').addEventListener('click', () => {
    if (!toolsMcp) return;
    if (!toolsMcp.swagger_url) {
      $('tools-scan-out').textContent = '请先在编辑里填写 Swagger 地址。';
      return;
    }
    const draftId = 't' + Date.now();
    BIZ_TOOLS.push({
      id: draftId,
      mcp_id: toolsMcp.id,
      name: toolsMcp.code.replace(/-/g, '_') + '_scanned_demo',
      method: 'GET',
      path: '/api/demo/scanned',
      level: 'read',
      published: false,
      desc: '扫描示例（演示）'
    });
    saveBizMcp();
    $('tools-scan-out').textContent = '已扫到示例接口 1 条（演示数据），请勾选发布。';
    renderTools();
  });

  $('tools-save').addEventListener('click', () => {
    [...$('tools-rows').querySelectorAll('tr[data-tid]')].forEach((tr) => {
      const t = BIZ_TOOLS.find((x) => x.id === tr.dataset.tid);
      if (!t) return;
      t.published = tr.querySelector('[data-pub]').checked;
      t.level = tr.querySelector('[data-level]').value;
    });
    saveBizMcp();
    toolsDlg.close();
    render();
  });

  $('mcp-del-ok').addEventListener('click', () => {
    if (!removing) return;
    const id = removing.id;
    window.BIZ_MCPS = BIZ_MCPS.filter((m) => m.id !== id);
    window.BIZ_TOOLS = BIZ_TOOLS.filter((t) => t.mcp_id !== id);
    window.BIZ_PERMS = BIZ_PERMS.filter((p) => p.mcp_id !== id);
    saveBizMcp();
    removing = null;
    del.close();
    render();
  });

  render();
})();
