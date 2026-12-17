(() => {
  const q = new URLSearchParams(location.search);
  const code = q.get('code') || 'new';
  const isNew = code === 'new';
  const sys = isNew ? null : systemByCode(code);
  const mode = isNew ? 'edit' : (q.get('mode') || 'view');
  const $ = x => document.getElementById(x);
  const canEdit = (by('ry-demo-role') || {}).value === '平台管理员' && mode === 'edit';
  const REQ_FIELDS = [
    ['s-req-module', '模块'],
    ['s-req-user', '使用人登录账号'],
    ['s-req-username', '使用人姓名'],
    ['s-req-trace', '链路追踪 ID']
  ];

  $('sd-h1').textContent = isNew ? '新增系统' : '系统详情';
  $('sd-title').textContent = isNew ? '新增系统' : sys.name;
  $('sd-crumb').textContent = isNew ? '新增系统' : sys.name;
  $('sd-mode').textContent = canEdit ? '平台管理员 · 编辑' : '只读';
  document.querySelectorAll('[data-existing]').forEach(el => { el.hidden = isNew; });

  if (sys) {
    $('s-code').value = sys.code;
    $('s-name').value = sys.name;
    $('s-owner').value = sys.owner;
    $('s-access').value = sys.access;
    $('s-min').value = sys.minSdk === '—' ? '' : sys.minSdk;
    $('s-status').value = sys.status;
    const req = sys.requiredFields || [];
    REQ_FIELDS.forEach(([id, label]) => { $(id).checked = req.includes(label); });
  }
  // 契约勾选对接入方式无差别生效：校验按 Key 类型分野（应用 Key 强制、个人/客户 Key 免），与 HTTP/SDK 接入无关
  REQ_FIELDS.forEach(([id]) => { $(id).disabled = !canEdit; });
  ['s-code', 's-name', 's-owner', 's-access', 's-min', 's-status'].forEach(x => { $(x).disabled = !canEdit || (x === 's-code' && !isNew); });
  $('s-save').hidden = !canEdit;

  // 模块：调用上报自动捕获，无需登记；首见 7 天内标「新」
  const modBody = $('s-modules');
  (sys ? SYSTEM_MODULES[sys.code] || [] : []).forEach(m => {
    const tr = modBody.insertRow();
    tr.innerHTML = `<td class="ry-cellname">${m.module}${m.fresh ? ' <span class="ry-tag ry-tag--warn">新</span>' : ''}</td>` +
      `<td>${m.first} / ${m.last}</td><td>${m.calls.toLocaleString('en-US')}</td>` +
      `<td>${m.users.map(u => `${u.login}（${u.name}）`).join('、')}</td>`;
  });
  // 使用人：登录名 + 姓名，按登录名去重
  const userBody = $('s-users');
  (sys ? systemUsers(sys.code) : []).forEach(u => {
    const tr = userBody.insertRow();
    tr.innerHTML = `<td class="ry-cellname">${u.login}${u.fresh ? ' <span class="ry-tag ry-tag--warn">新</span>' : ''}</td>` +
      `<td>${u.name || '—'}</td><td>${[...new Set(u.modules)].join('、')}</td><td>${u.calls.toLocaleString('en-US')}</td>`;
  });

  $('s-save').addEventListener('click', () => {
    const out = $('s-output');
    const data = {
      code: $('s-code').value.trim(),
      name: $('s-name').value.trim(),
      owner: $('s-owner').value.trim(),
      access: $('s-access').value,
      minSdk: $('s-min').value.trim() || '—',
      status: $('s-status').value,
      requiredFields: REQ_FIELDS.filter(([id]) => $(id).checked).map(([, label]) => label)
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
    }
    saveSystems();
    location.href = 'systems.html';
  });
})();
