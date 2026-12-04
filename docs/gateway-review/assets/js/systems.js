(() => {
  const body = by('sys-rows');
  const editable = () => (by('ry-demo-role') || {}).value === '平台管理员';
  function render() {
    body.replaceChildren();
    SYSTEMS.forEach(s => {
      const mods = SYSTEM_MODULES[s.code] || [];
      const reg = mods.filter(m => m.registered).length;
      const unreg = mods.length - reg;
      const tr = body.insertRow();
      tr.insertCell().innerHTML = `<a class="ry-cellname" href="system-detail.html?code=${s.code}&mode=view">${s.name}</a><br><small class="ry-hint">${s.code}</small>`;
      tr.insertCell().textContent = s.kind + ' · ' + s.owner;
      tr.insertCell().textContent = s.access;
      tr.insertCell().textContent = s.sdk;
      tr.insertCell().textContent = s.keyBind;
      tr.insertCell().textContent = reg;
      tr.insertCell().innerHTML = unreg ? `<span class="ry-tag ry-tag--warn">${unreg} 个未登记</span>` : '0';
      tr.insertCell().innerHTML = s.status === '启用' ? '<span class="ry-tag ry-tag--ok">启用</span>' : '<span class="ry-tag ry-tag--muted">停用</span>';
      tr.insertCell().innerHTML = `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="system-detail.html?code=${s.code}&mode=${editable() ? 'edit' : 'view'}">${editable() ? '编辑' : '详情'}</a>`;
    });
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
