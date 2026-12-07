(() => {
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const typeText = t => (t === '模型' ? '模型' : '内部服务');
  function render() {
    const body = document.getElementById('key-rows');
    body.replaceChildren();
    API_KEYS.forEach(k => {
      const tr = body.insertRow();
      tr.innerHTML =
        `<td class="ry-cellname">${esc(k.name)}<br><small class="ry-hint">${esc(k.fp)}</small></td>` +
        `<td>${esc(typeText(k.type))}</td>` +
        `<td>${esc(k.customer || (k.owner && k.owner.kind === '外部客户' ? k.owner.name : '') || '不绑定')}</td>` +
        `<td>${esc(k.used)}</td>` +
        `<td>${k.expiry === '无限期' || !k.expiry ? '<span class="ry-tag ry-tag--warn">无限期</span>' : esc(k.expiry)}</td>` +
        `<td><span class="ry-tag ${k.status === '启用' ? 'ry-tag--ok' : 'ry-tag--muted'}">${esc(k.status)}</span></td>` +
        `<td><a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-detail.html?id=${k.id}&mode=view">详情</a> ` +
        `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-detail.html?id=${k.id}&mode=edit" data-demo-roles="平台管理员,应用负责人">编辑</a></td>`;
    });
    if (!body.rows.length) body.innerHTML = '<tr><td colspan="7" class="ry-hint">暂无 Key。</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
