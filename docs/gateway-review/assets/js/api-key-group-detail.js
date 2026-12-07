(() => {
  const q = new URLSearchParams(location.search);
  const id = q.get('id') || 'new';
  const isNew = id === 'new';
  const group = isNew ? null : KEY_GROUPS.find(g => g.id === id);
  const mode = isNew ? 'edit' : (q.get('mode') || 'view');
  const $ = x => document.getElementById(x);
  const canEdit = ($('ry-demo-role') || {}).value === '平台管理员' && mode === 'edit';
  // 目录：模型取「模型」页已发布的别名；已停用别名若仍在本分组中，保留显示以便移除
  const CATALOG = {
    get '模型'() { return [...new Set([...resourceCatalog('模型'), ...(group && group.type === '模型' ? group.resources : [])])]; },
    get '对外服务'() { return resourceCatalog('对外服务'); }
  };
  let type = group ? group.type : (q.get('type') || '模型');
  let special = group ? group.special.map(x => ({ ...x })) : [];
  let selected = group ? [...group.resources] : [];

  $('gd-h1').textContent = isNew ? '新增分组' : '分组详情';
  $('gd-title').textContent = isNew ? '新增分组' : group.name;
  $('gd-crumb').textContent = isNew ? '新增分组' : group.name;
  $('gd-mode').textContent = canEdit ? '编辑' : '只读';
  $('g-name').value = group ? group.name : '';
  $('g-type').value = type;
  $('g-base').value = group ? group.base : 1.0;
  $('g-order').value = group ? group.order : 1;
  $('g-status').value = group ? group.status : '启用';
  $('g-type').disabled = !isNew;
  document.querySelectorAll('[data-existing]').forEach(el => { el.hidden = isNew; });
  if (group) {
    const keys = API_KEYS.filter(k => k.group === group.name).map(k => k.name);
    $('g-keys').textContent = keys.length ? keys.join('、') : '暂无 Key 关联';
  }

  function renderResources() {
    const box = $('g-resources');
    box.replaceChildren();
    const list = document.createElement('div');
    list.className = 'ry-table__wrap';
    list.innerHTML = '<table class="ry-table"><thead><tr><th>选择</th><th>资源</th><th>生效倍率</th></tr></thead><tbody></tbody></table>';
    const tbody = list.querySelector('tbody');
    CATALOG[type].forEach(res => {
      const sp = special.find(x => x.res === res);
      const m = type === '模型' && window.modelByAlias ? modelByAlias(res) : null;
      const stale = type === '模型' && (!m || m.status !== '已发布');
      const tr = tbody.insertRow();
      tr.innerHTML = `<td><input type="checkbox" ${selected.includes(res) ? 'checked' : ''} ${canEdit ? '' : 'disabled'}></td><td>${res}${stale ? ` <span class="ry-tag ry-tag--warn">${m ? m.status : '已删除'} · 请移除</span>` : ''}</td><td>${sp ? sp.ratio.toFixed(1) + '×（特殊）' : (Number($('g-base').value) || 1).toFixed(1) + '×（分组）'}</td>`;
      tr.querySelector('input').addEventListener('change', e => {
        selected = e.target.checked ? [...new Set([...selected, res])] : selected.filter(x => x !== res);
        renderResources();
        renderSpecial();
      });
    });
    box.append(list);
  }
  function renderSpecial() {
    const tbody = $('g-special');
    tbody.replaceChildren();
    special.forEach((x, i) => {
      const tr = tbody.insertRow();
      tr.innerHTML = `<td>${x.res}</td><td><input class="ry-input" type="number" min="0.1" step="0.1" value="${x.ratio}" style="width:100px" ${canEdit ? '' : 'disabled'}></td><td>覆盖分组调用倍率</td><td>${canEdit ? '<button type="button" class="ry-btn ry-btn--sm ry-btn--ghost">删除</button>' : ''}</td>`;
      tr.querySelector('input').addEventListener('input', e => { x.ratio = Number(e.target.value); });
      const del = tr.querySelector('button');
      if (del) del.addEventListener('click', () => { special.splice(i, 1); renderSpecial(); });
    });
    if (!special.length) tbody.innerHTML = '<tr><td colspan="4" class="ry-hint">未设置特殊倍率，资源按分组调用倍率计价。</td></tr>';
  }
  $('g-add-sp').addEventListener('click', () => {
    const free = CATALOG[type].filter(r => selected.includes(r) && !special.some(x => x.res === r));
    if (!free.length) { $('g-output').textContent = '请先在可用资源中勾选资源，再添加特殊倍率。'; return; }
    special.push({ res: free[0], ratio: 1.5 });
    renderSpecial();
  });
  $('g-base').addEventListener('input', renderResources);
  $('g-type').addEventListener('change', () => { type = $('g-type').value; selected = []; special = []; renderResources(); renderSpecial(); });
  ['g-name', 'g-base', 'g-order', 'g-status'].forEach(x => { $(x).disabled = !canEdit; });
  $('g-type').disabled = !isNew || !canEdit;
  $('g-add-sp').hidden = !canEdit;
  $('g-save').hidden = !canEdit;
  renderResources();
  renderSpecial();

  $('g-save').addEventListener('click', () => {
    const out = $('g-output');
    const name = $('g-name').value.trim();
    const base = Number($('g-base').value);
    if (!name) { out.textContent = '保存被拒绝：分组名称必填。'; return; }
    if (KEY_GROUPS.some(g => g.name === name && g.id !== (group ? group.id : ''))) { out.textContent = '保存被拒绝：分组名称已存在。'; return; }
    if (!(base >= 0.1)) { out.textContent = '保存被拒绝：调用倍率不小于 0.1。'; return; }
    if (!selected.length) { out.textContent = '保存被拒绝：至少选择一项可用资源。'; return; }
    if (special.some(x => !(x.ratio >= 0.1))) { out.textContent = '保存被拒绝：特殊倍率不小于 0.1。'; return; }
    const stale = type === '模型' ? selected.filter(r => !resourceCatalog('模型').includes(r)) : [];
    if (stale.length) { out.textContent = `保存被拒绝：${stale.join('、')} 不是已发布的模型别名，请取消勾选。`; return; }
    const terr = groupTransitionError(group, $('g-status').value);
    if (terr) { out.textContent = '保存被拒绝：' + terr; return; }
    const data = { name, type, base, order: Number($('g-order').value) || 1, status: $('g-status').value, resources: [...selected], special: special.filter(x => selected.includes(x.res)) };
    if (group) Object.assign(group, data);
    else KEY_GROUPS.push({ id: 'g' + (Math.max(0, ...KEY_GROUPS.map(g => Number(g.id.slice(1)))) + 1), ...data });
    saveKeys();
    location.href = 'api-key-groups.html';
  });
})();
