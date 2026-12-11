(() => {
  const body = by('vendor-rows');
  const out = by('vendor-out');
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const STATUS_TAG = { '启用': 'ry-tag--ok', '待验证': 'ry-tag--muted', '已停用': 'ry-tag--warn' };
  const admin = () => (by('ry-demo-role') || {}).value === '平台管理员';

  function act(v, next) {
    const err = vendorTransitionError(v, next);
    if (err) { out.textContent = err; return; }
    v.status = next;
    saveVendors();
    out.textContent = `「${v.name}」已${next === '启用' ? '启用' : '停用'}${next === '已停用' ? '，其上游模型已退出候选调度，探测已暂停' : ''}。`;
    render();
  }
  function remove(v) {
    if (v.status !== '待验证') { out.textContent = '只有待验证的渠道可以删除；已启用过的渠道请改为停用。'; return; }
    VENDORS.splice(VENDORS.indexOf(v), 1);
    saveVendors();
    out.textContent = `已删除待验证渠道「${v.name}」。`;
    render();
  }

  function render() {
    body.replaceChildren();
    VENDORS.forEach(v => {
      const tr = body.insertRow();
      const h = v.health;
      const healthHtml = v.status === '待验证'
        ? '<span class="ry-hint">未探测</span>'
        : v.status === '已停用'
          ? '<span class="ry-hint">已暂停探测</span>'
          : `<b>${h.score}</b> <span class="ry-tag ${h.tagCls}">${esc(h.status)}</span>`;
      tr.innerHTML =
        `<td class="ry-cellname">${esc(v.name)}</td><td>${esc(v.proto)}</td>` +
        `<td><span class="ry-tag ${STATUS_TAG[v.status]}">${esc(v.status)}</span></td>` +
        `<td>${healthHtml}</td><td>${v.status === '启用' ? esc(h.lastProbe) : '—'}</td>` +
        `<td>${esc(v.usage.billing)}</td><td class="ry-hint">待接入</td><td></td>`;
      const ops = tr.cells[7];
      ops.innerHTML = `<a class="ry-btn ry-btn--sm" href="vendor-detail.html?id=${v.id}&mode=view">详情</a> ` +
        `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="vendor-detail.html?id=${v.id}&mode=edit" data-demo-roles="平台管理员">${v.status === '待验证' ? '去验证' : '编辑'}</a> `;
      if (admin()) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'ry-btn ry-btn--sm ry-btn--ghost';
        if (v.status === '启用') {
          btn.textContent = '停用';
          btn.onclick = () => act(v, '已停用');
        } else if (v.status === '已停用') {
          btn.textContent = '重新启用';
          btn.onclick = () => act(v, '启用');
        } else {
          const enable = document.createElement('button');
          enable.type = 'button';
          enable.className = 'ry-btn ry-btn--sm ry-btn--ghost';
          enable.textContent = '启用';
          enable.onclick = () => act(v, '启用');
          ops.append(enable);
          btn.textContent = '删除';
          btn.onclick = () => remove(v);
        }
        ops.append(btn);
      }
    });
    if (!body.rows.length) body.innerHTML = '<tr><td colspan="8" class="ry-hint">暂无渠道。</td></tr>';
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
