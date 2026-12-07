(() => {
  const q = new URLSearchParams(location.search);
  const code = q.get('code') || 'new';
  const isNew = code === 'new';
  const sys = isNew ? null : systemByCode(code);
  const mode = isNew ? 'edit' : (q.get('mode') || 'view');
  const $ = x => document.getElementById(x);
  const canEdit = (by('ry-demo-role') || {}).value === '平台管理员' && mode === 'edit';
  const accessMap = { 'Python SDK': 'Python SDK', 'Java SDK': 'Java SDK', 'Python SDK / Java SDK': 'Python SDK / Java SDK', 'HTTP 直连（不做来源校验）': 'HTTP 直连' };

  $('sd-h1').textContent = isNew ? '新增系统' : '系统详情';
  $('sd-title').textContent = isNew ? '新增系统' : sys.name;
  $('sd-crumb').textContent = isNew ? '新增系统' : sys.name;
  $('sd-mode').textContent = canEdit ? '平台管理员 · 编辑' : '只读';
  document.querySelectorAll('[data-existing]').forEach(el => { el.hidden = isNew; });

  if (sys) {
    $('s-code').value = sys.code;
    $('s-name').value = sys.name;
    $('s-owner').value = sys.owner;
    $('s-access').value = accessMap[sys.access] || 'HTTP 直连';
    $('s-min').value = sys.minSdk === '—' ? '' : sys.minSdk;
    $('s-status').value = sys.status;
    const req = sys.requiredFields || [];
    $('s-req-module').checked = req.includes('模块');
    $('s-req-user').checked = req.includes('使用人');
  }
  // 必传来源字段：HTTP 直连不做来源校验，契约勾选无效
  function refreshContract() {
    const http = $('s-access').value === 'HTTP 直连';
    ['s-req-module', 's-req-user'].forEach(x => { $(x).disabled = http || !canEdit; });
  }
  $('s-access').addEventListener('change', refreshContract);
  ['s-code', 's-name', 's-owner', 's-access', 's-min', 's-status'].forEach(x => { $(x).disabled = !canEdit || (x === 's-code' && !isNew); });
  refreshContract();
  $('s-save').hidden = !canEdit;

  // 模块：来自日志，可补充登记名称与负责人
  const modBody = $('s-modules');
  (sys ? SYSTEM_MODULES[sys.code] || [] : []).forEach((m, i) => {
    const tr = modBody.insertRow();
    tr.dataset.index = i;
    tr.innerHTML = `<td class="ry-cellname">${m.module}</td>` +
      `<td><input class="ry-input" data-k="label" value="${m.label || ''}" placeholder="未登记"></td>` +
      `<td><input class="ry-input" data-k="owner" value="${m.owner || ''}" placeholder="负责人"></td>` +
      `<td>${m.first} / ${m.last}</td><td>${m.calls.toLocaleString('en-US')}</td><td>${m.users.join('、')}</td>` +
      `<td><label class="ry-switch-field"><input type="checkbox" data-k="registered"${m.registered ? ' checked' : ''}${canEdit ? '' : ' disabled'}><span>${m.registered ? '已登记' : '未登记'}</span></label></td>`;
    tr.querySelectorAll('input[data-k]').forEach(el => { el.disabled = !canEdit; });
  });
  const userBody = $('s-users');
  (sys ? systemUsers(sys.code) : []).forEach(u => {
    const tr = userBody.insertRow();
    tr.innerHTML = `<td class="ry-cellname">${u.user}</td><td>${[...new Set(u.modules)].join('、')}</td><td>${u.calls.toLocaleString('en-US')}</td>`;
  });

  $('s-save').addEventListener('click', () => {
    const out = $('s-output');
    const data = {
      code: $('s-code').value.trim(),
      name: $('s-name').value.trim(),
      owner: $('s-owner').value.trim(),
      access: $('s-access').value === 'HTTP 直连' ? 'HTTP 直连（不做来源校验）' : $('s-access').value,
      minSdk: $('s-min').value.trim() || '—',
      status: $('s-status').value,
      requiredFields: $('s-access').value === 'HTTP 直连' ? [] : [$('s-req-module').checked && '模块', $('s-req-user').checked && '使用人'].filter(Boolean)
    };
    if (!/^[a-z0-9][a-z0-9-]{1,31}$/.test(data.code)) { out.textContent = '保存被拒绝：系统编码须为 2–32 位小写字母、数字或连字符。'; return; }
    if (!data.name || !data.owner) { out.textContent = '保存被拒绝：系统名称与负责人必填。'; return; }
    if (isNew && SYSTEMS.some(s => s.code === data.code)) { out.textContent = '保存被拒绝：系统编码已存在。'; return; }
    if (isNew && SYSTEMS.some(s => s.name === data.name)) { out.textContent = '保存被拒绝：系统名称已存在，规则按名称引用系统。'; return; }
    if (isNew) {
      SYSTEMS.push({ ...data, sdk: data.access.startsWith('HTTP') ? '—' : '待上报' });
      SYSTEM_MODULES[data.code] = [];
    } else {
      Object.assign(sys, data);
      const mods = SYSTEM_MODULES[sys.code] || [];
      [...modBody.rows].forEach(tr => {
        const m = mods[Number(tr.dataset.index)];
        if (!m) return;
        m.label = tr.querySelector('[data-k=label]').value.trim();
        m.owner = tr.querySelector('[data-k=owner]').value.trim();
        m.registered = tr.querySelector('[data-k=registered]').checked;
      });
    }
    saveSystems();
    location.href = 'systems.html';
  });
})();
