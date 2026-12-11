(() => {
  const q = new URLSearchParams(location.search);
  const name = q.get('name') || 'new';
  const isNew = name === 'new';
  const api = isNew ? null : apiByName(decodeURIComponent(name));
  const mode = isNew ? 'edit' : (q.get('mode') || 'view');
  const $ = x => document.getElementById(x);
  const canEdit = (by('ry-demo-role') || {}).value === '平台管理员' && mode === 'edit';

  $('ad-h1').textContent = isNew ? '新增 API' : 'API 详情';
  $('ad-title').textContent = isNew ? '新增 API' : api.name;
  $('ad-crumb').textContent = isNew ? '新增 API' : api.name;
  $('ad-mode').textContent = canEdit ? '平台管理员 · 编辑' : '只读';
  document.querySelectorAll('[data-existing]').forEach(el => { el.hidden = isNew; });

  if (api) {
    $('a-name').value = api.name;
    $('a-kind').value = api.kind;
    $('a-service').value = api.service;
    $('a-owner').value = api.owner;
    $('a-billing').value = api.billing;
    $('a-price').value = api.price;
    $('a-status').value = api.status;
    $('a-keys').textContent = api.keys;
    $('a-add-rule').href = `routing-rule.html?level=API&id=new&sys=${encodeURIComponent(api.name)}`;
    const rows = ROUTE_RULES.filter(r => r.level === 'API' && r.target === api.name);
    $('a-rules').replaceChildren();
    if (!rows.length) {
      $('a-rules').innerHTML = '<tr><td colspan="6" class="ry-hint">未设置 API 层规则，调用按网关默认限额处理。</td></tr>';
    }
    rows.forEach(r => {
      const tr = $('a-rules').insertRow();
      tr.innerHTML = `<td><a href="routing-rule.html?id=${r.id}&mode=${canEdit ? 'edit' : 'view'}">${r.metric}</a></td><td>${r.window}</td><td>${ruleThreshold(r)}</td><td>${r.action}</td><td>${r.used}</td><td>${r.status}</td>`;
    });
  } else {
    $('a-add-rule').hidden = true;
  }

  ['a-name', 'a-kind', 'a-service', 'a-owner', 'a-billing', 'a-price', 'a-status'].forEach(x => {
    $(x).disabled = !canEdit || (x === 'a-name' && !isNew);
  });
  $('a-save').hidden = !canEdit;

  $('a-save').addEventListener('click', () => {
    const out = $('a-output');
    const data = {
      name: $('a-name').value.trim(),
      kind: $('a-kind').value,
      service: $('a-service').value.trim(),
      owner: $('a-owner').value.trim(),
      billing: $('a-billing').value,
      price: $('a-price').value.trim() || '待发布价目',
      status: $('a-status').value
    };
    if (!data.name || !data.service || !data.owner) { out.textContent = '保存被拒绝：名称、所属服务、负责人必填。'; return; }
    if (isNew && APIS.some(a => a.name === data.name)) { out.textContent = '保存被拒绝：API 名称已存在。'; return; }
    if (isNew) APIS.push({ ...data, keys: 0 });
    else Object.assign(api, data);
    saveApis();
    location.href = 'api-services.html';
  });
})();
