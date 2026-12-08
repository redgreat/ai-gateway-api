(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const grantDlg = $('grant-dialog');
  const detailDlg = $('detail-dialog');
  let detailKeyId = null;

  function keyById(id) {
    return (window.API_KEYS || []).find((k) => k.id === id);
  }
  function serviceKeys() {
    return (window.API_KEYS || []).filter((k) => k.type === '内部服务' && k.status === '启用');
  }
  function permsOfKey(keyId) {
    return BIZ_PERMS.filter((p) => p.key_id === keyId);
  }
  function wlOfKey(keyId) {
    return BIZ_WL.filter((w) => w.key_id === keyId);
  }

  function groupedRows() {
    const q = $('q').value.trim().toLowerCase();
    const lv = $('lv').value;
    const map = new Map();
    BIZ_PERMS.forEach((p) => {
      if (lv !== 'all' && p.level !== lv) return;
      const key = keyById(p.key_id);
      const mcp = bizMcpById(p.mcp_id);
      if (!key || !mcp) return;
      const hay = [key.name, key.fp, mcp.name, mcp.code].join(' ').toLowerCase();
      if (q && !hay.includes(q)) return;
      if (!map.has(p.key_id)) map.set(p.key_id, []);
      map.get(p.key_id).push(p);
    });
    return [...map.entries()];
  }

  function toolSummary(p) {
    if (!p.tool_ids || !p.tool_ids.length) return '全部已发布工具';
    return p.tool_ids.length + ' 个工具';
  }

  function render() {
    const groups = groupedRows();
    $('perm-count').textContent = '共 ' + BIZ_PERMS.length + ' 条授权 · ' + groups.length + ' 把 Key';
    $('perm-rows').innerHTML = groups.length ? groups.map(([keyId, perms]) => {
      const key = keyById(keyId);
      const mcps = perms.map((p) => {
        const m = bizMcpById(p.mcp_id);
        return esc(m ? m.name : p.mcp_id);
      }).join('、');
      const levels = [...new Set(perms.map((p) => p.level === 'write' ? '读写' : '只读'))].join(' / ');
      const scopes = perms.map(toolSummary).join('；');
      const wl = wlOfKey(keyId);
      return '<tr><td class="ry-cellname">' + esc(key.name) + '<div class="ry-hint">' + esc(key.fp) + '</div></td><td>' + esc(key.type) + '</td><td>' + (key.status === '启用' ? '<span class="ry-tag ry-tag--ok">启用</span>' : '<span class="ry-tag ry-tag--warn">停用</span>') + '</td><td>' + mcps + '</td><td>' + esc(scopes) + '</td><td>' + esc(levels) + '</td><td>' + (wl.length ? wl.map((w) => esc(w.cidr)).join('、') : '—') + '</td><td><button type="button" class="ry-btn ry-btn--sm" data-detail="' + keyId + '">详情</button></td></tr>';
    }).join('') : '<tr><td colspan="8" class="ry-hint">暂无授权。点右上角「授权 MCP」。</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
    document.dispatchEvent(new CustomEvent('demo-role-changed', { detail: { role: sessionStorage.getItem('gateway-demo-role') || '平台管理员', loggedIn: sessionStorage.getItem('gateway-demo-logged-out') !== '1' } }));
  }

  function fillGrantKeys() {
    const keys = serviceKeys();
    $('grant-key').innerHTML = keys.length ? keys.map((k) => '<option value="' + k.id + '">' + esc(k.name) + ' · ' + esc(k.fp) + '</option>').join('') : '<option value="">无可用内部服务 Key</option>';
  }
  function fillGrantMcps() {
    const mcps = BIZ_MCPS.filter((m) => m.status === 'enabled');
    $('grant-mcp').innerHTML = mcps.length ? mcps.map((m) => '<option value="' + m.id + '">' + esc(m.name) + '（' + esc(m.code) + '）</option>').join('') : '<option value="">无启用的 MCP</option>';
  }
  function renderGrantTools() {
    const mcpId = $('grant-mcp').value;
    const q = $('tool-q').value.trim().toLowerCase();
    const tools = bizToolsOf(mcpId).filter((t) => t.published).filter((t) => !q || (t.name + t.path).toLowerCase().includes(q));
    $('grant-tools').innerHTML = tools.length ? tools.map((t) =>
      '<label style="display:block;margin:4px 0"><input type="checkbox" data-tid="' + t.id + '"> <span class="ry-code">' + esc(t.name) + '</span> · ' + esc(t.method) + ' ' + esc(t.path) + ' · ' + (t.level === 'write' ? '写入' : '只读') + '</label>'
    ).join('') : '<p class="ry-hint">该 MCP 还没有已发布工具，请先到接入管理配置工具。</p>';
  }

  function openGrant(presetKeyId) {
    fillGrantKeys();
    fillGrantMcps();
    if (presetKeyId) $('grant-key').value = presetKeyId;
    $('grant-level').value = 'read';
    $('tool-q').value = '';
    $('grant-out').textContent = '';
    renderGrantTools();
    grantDlg.showModal();
  }

  function openDetail(keyId) {
    detailKeyId = keyId;
    const key = keyById(keyId);
    $('detail-key').innerHTML = '<b>' + esc(key.name) + '</b> · ' + esc(key.fp);
    const perms = permsOfKey(keyId);
    $('detail-list').innerHTML = perms.length ? '<ul>' + perms.map((p) => {
      const m = bizMcpById(p.mcp_id);
      return '<li style="margin:8px 0"><b>' + esc(m ? m.name : p.mcp_id) + '</b> · ' + (p.level === 'write' ? '读写' : '只读') + ' · ' + esc(toolSummary(p)) +
        ' <button type="button" class="ry-btn ry-btn--sm ry-btn--danger" data-revoke="' + p.id + '" data-demo-roles="平台管理员">移除</button></li>';
    }).join('') + '</ul>' : '<p class="ry-hint">暂无授权</p>';
    renderWl();
    detailDlg.showModal();
    document.dispatchEvent(new CustomEvent('demo-role-changed', { detail: { role: sessionStorage.getItem('gateway-demo-role') || '平台管理员', loggedIn: sessionStorage.getItem('gateway-demo-logged-out') !== '1' } }));
  }

  function renderWl() {
    const list = wlOfKey(detailKeyId);
    $('wl-list').innerHTML = list.length ? '<ul>' + list.map((w) => '<li class="ry-code">' + esc(w.cidr) + '</li><span class="ry-hint"> ' + esc(w.desc || '') + '</span> <button type="button" class="ry-btn ry-btn--sm" data-wldel="' + w.id + '" data-demo-roles="平台管理员">删除</button>').join('') + '</ul>' : '<p class="ry-hint">未设置</p>';
  }

  $('perm-add').addEventListener('click', () => openGrant(null));
  $('q').addEventListener('input', render);
  $('lv').addEventListener('change', render);
  $('grant-mcp').addEventListener('change', renderGrantTools);
  $('tool-q').addEventListener('input', renderGrantTools);

  $('perm-rows').addEventListener('click', (event) => {
    const btn = event.target.closest('button[data-detail]');
    if (btn) openDetail(btn.dataset.detail);
  });

  $('grant-save').addEventListener('click', () => {
    const keyId = $('grant-key').value;
    const mcpId = $('grant-mcp').value;
    if (!keyId || !mcpId) {
      $('grant-out').textContent = '请选择 Key 和 MCP。';
      return;
    }
    const toolIds = [...$('grant-tools').querySelectorAll('input[data-tid]:checked')].map((el) => el.dataset.tid);
    const exist = BIZ_PERMS.find((p) => p.key_id === keyId && p.mcp_id === mcpId);
    if (exist) {
      exist.tool_ids = toolIds;
      exist.level = $('grant-level').value;
      exist.updated_at = new Date().toISOString().slice(0, 10);
    } else {
      BIZ_PERMS.push({
        id: 'bp' + Date.now(),
        key_id: keyId,
        mcp_id: mcpId,
        tool_ids: toolIds,
        level: $('grant-level').value,
        updated_at: new Date().toISOString().slice(0, 10)
      });
    }
    saveBizMcp();
    grantDlg.close();
    render();
  });

  $('detail-list').addEventListener('click', (event) => {
    const btn = event.target.closest('button[data-revoke]');
    if (!btn) return;
    window.BIZ_PERMS = BIZ_PERMS.filter((p) => p.id !== btn.dataset.revoke);
    saveBizMcp();
    openDetail(detailKeyId);
    render();
  });

  $('wl-add').addEventListener('click', () => {
    const cidr = $('wl-cidr').value.trim();
    if (!cidr || cidr === '0.0.0.0/0') {
      $('wl-out').textContent = '请填写合法网段，不要填 0.0.0.0/0。';
      return;
    }
    BIZ_WL.push({ id: 'bw' + Date.now(), key_id: detailKeyId, cidr, desc: $('wl-desc').value.trim() });
    saveBizMcp();
    $('wl-cidr').value = '';
    $('wl-desc').value = '';
    $('wl-out').textContent = '';
    renderWl();
    render();
  });
  $('wl-list').addEventListener('click', (event) => {
    const btn = event.target.closest('button[data-wldel]');
    if (!btn) return;
    window.BIZ_WL = BIZ_WL.filter((w) => w.id !== btn.dataset.wldel);
    saveBizMcp();
    renderWl();
    render();
  });
  $('detail-grant').addEventListener('click', () => {
    detailDlg.close();
    openGrant(detailKeyId);
  });

  render();
})();
