(() => {
  const q = new URLSearchParams(location.search);
  const id = q.get('id') || 'new';
  const isNew = id === 'new';
  const key = isNew ? null : API_KEYS.find(k => k.id === id);
  const mode = isNew ? 'edit' : (q.get('mode') || 'view');
  const $ = x => document.getElementById(x);
  const canEdit = ($('ry-demo-role') || {}).value !== '审计员' && mode === 'edit';
  const type = key ? key.type : (q.get('type') || '模型');
  const CATALOG = {
    '模型': ['chat-default', 'vision-default'],
    '对外服务': ['DB MCP · 报表库查询', '库查询 API', '企业数据 · 企业查询', '拜访摘要（托管技能）']
  };
  const OWNERS = {
    '对接系统': () => SYSTEMS.filter(s => s.status === '启用').map(s => s.name),
    '外部客户': () => ['示例科技', '示例工作室'],
    '个人': () => ['U0009 张三', 'U0031 周宁']
  };
  let individual = key ? [...key.individual] : [];

  $('kd-h1').textContent = isNew ? '新增 Key' : 'Key 详情';
  $('kd-title').textContent = isNew ? '新增 ' + type + ' Key' : key.name;
  $('kd-crumb').textContent = isNew ? '新增 Key' : key.name;
  $('kd-mode').textContent = canEdit ? '编辑' : '只读';
  $('k-type').textContent = type + ' Key';
  $('k-scope-hint').textContent = type === '模型' ? '可选资源：模型别名' : '可选资源：API、MCP 工具、托管技能';
  $('k-name').value = key ? key.name : '';
  $('k-owner-kind').value = key ? key.owner.kind : '对接系统';
  $('k-expiry').value = key ? key.expiry : '2027-06-30';
  $('k-ip').value = key ? key.ip : '';
  $('k-status').value = key ? key.status : '启用';
  $('k-budget').value = key && key.budget ? key.budget : '';
  $('k-rpm').value = key && key.rpm ? key.rpm : '';
  $('k-tpm').value = key && key.tpm ? key.tpm : '';
  if (key) $('k-secret').textContent = '凭据指纹 ' + key.fp + '（明文仅在签发时展示一次）';

  // 访问分组：只列同类型分组
  const groupSel = $('k-group');
  groupSel.add(new Option('不关联分组（逐项授权）', ''));
  KEY_GROUPS.filter(g => g.type === type && g.status === '启用').forEach(g => groupSel.add(new Option(g.name, g.name)));
  groupSel.value = key ? key.group : '';

  function fillOwners(keep) {
    const sel = $('k-owner-name');
    sel.replaceChildren();
    OWNERS[$('k-owner-kind').value]().forEach(n => sel.add(new Option(n, n)));
    if (keep) sel.value = keep;
  }
  fillOwners(key ? key.owner.name : '');

  function group() {
    return KEY_GROUPS.find(g => g.name === groupSel.value);
  }
  function renderRes() {
    const g = group();
    const tbody = $('k-res');
    tbody.replaceChildren();
    CATALOG[type].forEach(res => {
      const inherited = !!(g && g.resources.includes(res));
      const checked = inherited || individual.includes(res);
      const ratio = g ? resourceRatio(g, res) : null;
      const tr = tbody.insertRow();
      tr.innerHTML = `<td><input type="checkbox" ${checked ? 'checked' : ''} ${inherited || !canEdit ? 'disabled' : ''}></td>` +
        `<td>${res}</td><td>${inherited ? '分组继承' : (checked ? '单独授权' : '未授权')}</td>` +
        `<td>${checked && ratio !== null ? ratio.toFixed(1) + '×' : '—'}</td>` +
        `<td class="ry-hint">${inherited ? '由访问分组统一授权，在分组中修改' : '勾选后单独授权，不随分组变化'}</td>`;
      const input = tr.querySelector('input');
      if (!inherited) input.addEventListener('change', e => {
        individual = e.target.checked ? [...new Set([...individual, res])] : individual.filter(x => x !== res);
        renderRes();
      });
    });
    $('k-group-ratio').textContent = g ? g.base.toFixed(1) + '×（' + g.name + '）' : '未关联分组';
  }
  groupSel.addEventListener('change', () => { individual = individual.filter(r => !(group() && group().resources.includes(r))); renderRes(); });
  $('k-owner-kind').addEventListener('change', () => fillOwners(''));

  ['k-name', 'k-owner-kind', 'k-owner-name', 'k-expiry', 'k-ip', 'k-status', 'k-group', 'k-budget', 'k-rpm', 'k-tpm'].forEach(x => { $(x).disabled = !canEdit; });
  $('k-save').hidden = !canEdit;
  renderRes();

  $('k-save').addEventListener('click', () => {
    const out = $('k-output');
    const name = $('k-name').value.trim();
    const res = [...$('k-res').querySelectorAll('input:checked')].map(i => i.closest('tr').cells[1].textContent);
    if (!name) { out.textContent = '保存被拒绝：名称必填。'; return; }
    if (!$('k-owner-name').value) { out.textContent = '保存被拒绝：请选择归属对象。'; return; }
    if (!groupSel.value && !individual.length) { out.textContent = '保存被拒绝：请关联访问分组或至少单独授权一项资源。'; return; }
    if (!res.length) { out.textContent = '保存被拒绝：至少授权一项资源。'; return; }
    const data = {
      name, type, owner: { kind: $('k-owner-kind').value, name: $('k-owner-name').value },
      group: groupSel.value, individual: individual.filter(r => !(group() && group().resources.includes(r))),
      expiry: $('k-expiry').value, budget: $('k-budget').value, rpm: $('k-rpm').value, tpm: $('k-tpm').value,
      ip: $('k-ip').value.trim(), status: $('k-status').value
    };
    if (key) Object.assign(key, data);
    else API_KEYS.push({ id: 'k' + (Math.max(0, ...API_KEYS.map(k => Number(k.id.slice(1)))) + 1), fp: 'gw_••••' + Math.random().toString(36).slice(2, 5).toUpperCase(), used: '¥0.00', ...data });
    saveKeys();
    location.href = 'keys.html';
  });
})();
