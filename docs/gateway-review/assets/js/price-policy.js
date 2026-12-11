(() => {
  const q = new URLSearchParams(location.search);
  const id = q.get('id') || 'new';
  const isNew = id === 'new';
  const policy = isNew ? null : PRICE_POLICIES.find(p => p.id === id);
  const $ = x => document.getElementById(x);
  const role = (by('ry-demo-role') || {}).value;
  const editable = role === '财务' || role === '平台管理员';
  const DAYS = ['工作日', '周末及节假日', '全部日期'];
  const PERIODS = ['峰', '谷', '平'];
  const TIME = '([01][0-9]|2[0-4]):[0-5][0-9]';

  $('pp-h1').textContent = isNew ? '新增策略' : '策略详情';
  $('pp-title').textContent = isNew ? '新增策略' : policy.name;
  $('pp-crumb').textContent = isNew ? '新增策略' : policy.name;
  $('pp-mode').textContent = editable ? '财务 · 可编辑' : '只读';
  $('pp-name').value = policy ? policy.name : '';
  // 状态：新增只能选草稿或已发布；已发布过的不能退回草稿
  PRICE_STATUSES.forEach(s => $('pp-status').add(new Option(s, s)));
  $('pp-status').value = policy ? policy.status : '草稿';
  // 已发布过的不能退回草稿，直接禁用；「已停用」保持可选，保存时检查绑定模型并说明原因
  if (policy && policy.status !== '草稿') $('pp-status').querySelector('option[value="草稿"]').disabled = true;
  $('pp-models').textContent = policy && policy.models.length ? policy.models.join('、') : '未绑定';
  document.querySelectorAll('[data-existing]').forEach(el => { el.hidden = isNew; });
  if (policy) $('pp-version').textContent = `v${policy.version || 1}` + (policy.status === '草稿' ? '（草稿，发布后为 v1）' : '');

  function bandRow(b) {
    const tr = $('pp-bands').insertRow();
    const sel = (opts, val) => `<select class="ry-input">${opts.map(o => `<option${o === val ? ' selected' : ''}>${o}</option>`).join('')}</select>`;
    tr.innerHTML = `<td>${sel(DAYS, b.day)}</td><td>${sel(PERIODS, b.period)}</td>` +
      `<td><input class="ry-input" data-time value="${b.start}" pattern="${TIME}" placeholder="HH:MM"></td>` +
      `<td><input class="ry-input" data-time value="${b.end}" pattern="${TIME}" placeholder="HH:MM"></td>` +
      `<td><input class="ry-input" type="number" min="0" step="0.001" value="${b.input}"></td>` +
      `<td><input class="ry-input" type="number" min="0" step="0.001" value="${b.output}"></td>` +
      `<td><button type="button" class="ry-btn ry-btn--sm ry-btn--ghost band-del">删除</button></td>`;
    tr.querySelector('.band-del').onclick = () => tr.remove();
    tr.querySelectorAll('input,select,button').forEach(el => { el.disabled = !editable; });
  }
  function readBands() {
    return [...$('pp-bands').rows].map(tr => {
      const [day, period] = [...tr.querySelectorAll('select')].map(s => s.value);
      const [start, end] = [...tr.querySelectorAll('input[data-time]')].map(i => i.value);
      const [input, output] = [...tr.querySelectorAll('input[type=number]')].map(i => Number(i.value));
      return { day, period, start, end, input, output };
    });
  }
  (policy ? policy.bands : [{ day: '工作日', period: '谷', start: '00:00', end: '09:00', input: 2, output: 8 }]).forEach(bandRow);

  ['pp-name', 'pp-status'].forEach(x => { $(x).disabled = !editable; });
  $('pp-save').hidden = !editable;
  $('pp-add').hidden = !editable;

  $('pp-add').onclick = () => {
    const last = $('pp-bands').rows[$('pp-bands').rows.length - 1];
    const end = last ? [...last.querySelectorAll('input[data-time]')].pop().value : '00:00';
    bandRow({ day: '工作日', period: '峰', start: end || '00:00', end: '24:00', input: 4, output: 16 });
  };
  $('pp-check').onclick = () => {
    const err = checkPolicyBands(readBands());
    $('pp-check-out').textContent = err ? '未通过：' + err : '时段覆盖通过。';
  };
  $('pp-save').onclick = () => {
    const out = $('pp-output');
    const name = $('pp-name').value.trim();
    if (!name) { out.textContent = '保存被拒绝：策略名称必填。'; return; }
    if (PRICE_POLICIES.some(p => p.name === name && p !== policy)) { out.textContent = '保存被拒绝：策略名称已存在。'; return; }
    const bands = readBands();
    if (bands.some(b => !b.start || !b.end || Number.isNaN(b.input) || Number.isNaN(b.output) || b.input < 0 || b.output < 0)) {
      out.textContent = '保存被拒绝：时间须为 HH:MM，单价不得为负数。'; return;
    }
    const err = checkPolicyBands(bands);
    if (err) { out.textContent = '保存被拒绝：' + err; return; }
    const status = $('pp-status').value;
    const terr = policyTransitionError(policy, status);
    if (terr) { out.textContent = '保存被拒绝：' + terr; return; }
    if (policy) {
      // 已发布策略改价：版本加一，记后台操作日志
      const priceChanged = JSON.stringify(policy.bands) !== JSON.stringify(bands);
      const wasPublished = policy.status === '已发布';
      Object.assign(policy, { name, status, bands });
      if (wasPublished && priceChanged) policy.version = (policy.version || 1) + 1;
      if (status === '已发布' && !policy.version) policy.version = 1;
    } else {
      const n = Math.max(0, ...PRICE_POLICIES.map(p => Number(String(p.id).replace(/\D/g, '')) || 0)) + 1;
      PRICE_POLICIES.push({ id: 'p' + n, name, status, models: [], bands, version: status === '已发布' ? 1 : 0 });
    }
    savePricePolicies();
    location.href = 'prices.html';
  };
})();
