(() => {
  const q = new URLSearchParams(location.search);
  const id = q.get('id') || 'new';
  const isNew = id === 'new';
  const rule = isNew ? null : ROUTE_RULES.find(r => r.id === id);
  const mode = isNew ? 'edit' : (q.get('mode') || 'view');
  const canEdit = (by('ry-demo-role') || {}).value === '平台管理员' && mode === 'edit';
  const $ = x => document.getElementById(x);
  const MODEL_ALIASES = ['chat-default', 'vision-default'];

  function parseTarget(lv, target) {
    if (lv === '模型' || lv === '对接系统' || lv === 'API' || !target) return { sys: target || '', rest: '' };
    const [sysName, ...tail] = target.split(' · ');
    return { sys: sysName, rest: tail.join(' · ') };
  }
  const init = rule ? parseTarget(rule.level, rule.target) : { sys: q.get('sys') || '', rest: q.get('rest') || '' };
  const level = rule ? rule.level : (q.get('level') || '模型');

  ROUTE_METRICS.forEach(m => $('f-metric').add(new Option(m, m)));
  ROUTE_WINDOWS.forEach(w => $('f-window').add(new Option(w, w)));
  ROUTE_ACTIONS.forEach(a => $('f-action').add(new Option(a, a)));
  MODEL_ALIASES.forEach(a => $('f-model').add(new Option(a, a)));
  APIS.forEach(a => $('f-api').add(new Option(a.name, a.name)));
  SYSTEMS.filter(s => s.status === '启用').forEach(s => $('f-system').add(new Option(`${s.name}（${s.code}）`, s.name)));

  function sysCode() {
    const s = systemByName($('f-system').value);
    return s ? s.code : '';
  }
  function refillModules(keep) {
    $('f-module').replaceChildren();
    (SYSTEM_MODULES[sysCode()] || []).forEach(m => $('f-module').add(new Option(m.module + (m.registered ? '' : '（未登记）'), m.module)));
    if (keep) $('f-module').value = keep;
  }
  function refillUsers(keep) {
    $('f-user').replaceChildren();
    systemUsers(sysCode()).forEach(u => $('f-user').add(new Option(u.user, u.user)));
    if (keep) $('f-user').value = keep;
  }

  $('f-level').replaceChildren();
  ROUTE_LEVELS.forEach(l => $('f-level').add(new Option(l, l)));
  $('f-level').value = level;
  $('f-metric').value = rule ? rule.metric : '请求频率';
  $('f-window').value = rule ? rule.window : '每分钟';
  $('f-threshold').value = rule ? rule.threshold : '';
  $('f-action').value = rule ? rule.action : '拒绝请求';
  $('f-note').value = rule ? rule.note || '' : '';
  $('f-model').value = level === '模型' && rule ? rule.target : 'chat-default';
  $('f-api').value = level === 'API' && rule ? rule.target : APIS[0].name;
  if (init.sys && systemByName(init.sys)) $('f-system').value = init.sys;
  refillModules(level === '模块' ? init.rest : '');
  refillUsers(level === '人员' ? init.rest : '');

  $('rr-h1').textContent = isNew ? '新增规则' : '规则详情';
  $('rr-title').textContent = isNew ? '新增规则' : rule.target;
  $('rr-crumb').textContent = isNew ? '新增规则' : rule.target;
  $('rr-mode').textContent = canEdit ? '编辑' : '只读';

  function target() {
    const lv = $('f-level').value;
    if (lv === '模型') return $('f-model').value;
    if (lv === 'API') return $('f-api').value;
    const sys = $('f-system').value;
    if (lv === '对接系统') return sys;
    if (lv === '模块') return sys && $('f-module').value ? `${sys} · ${$('f-module').value}` : '';
    return sys && $('f-user').value ? `${sys} · ${$('f-user').value}` : '';
  }
  function findParent(lv, sys, metric, window) {
    if (lv !== '模块' && lv !== '人员') return null;
    return ROUTE_RULES.find(r => r.level === '对接系统' && r.target === sys && r.metric === metric && r.window === window) || null;
  }
  function refreshLevel() {
    const lv = $('f-level').value;
    document.querySelectorAll('[data-levels]').forEach(tr => { tr.hidden = !tr.dataset.levels.split(',').includes(lv); });
    $('f-used').closest('tr').hidden = isNew || !rule;
    $('f-status').closest('tr').hidden = isNew || !rule;
    $('f-unit').textContent = ruleUnit($('f-metric').value);
    [...$('f-action').options].forEach(o => { o.disabled = lv !== '模型' && o.value.startsWith('熔断'); });
    refreshParent();
  }
  function refreshParent() {
    const lv = $('f-level').value;
    const p = findParent(lv, $('f-system').value, $('f-metric').value, $('f-window').value);
    $('f-parent').textContent = lv === '模型' ? '模型层没有上层'
      : lv === 'API' ? 'API 层没有上层，与调用方规则取最严'
      : lv === '对接系统' ? '对接系统层没有上层（模型层单独限制）'
      : p ? `对接系统「${p.target}」· ${ruleThreshold(p)}` : '无同指标同窗口的上层规则';
  }
  function setEditable(on) {
    ['f-level', 'f-model', 'f-api', 'f-system', 'f-module', 'f-user', 'f-metric', 'f-window', 'f-threshold', 'f-action', 'f-note'].forEach(x => { $(x).disabled = !on; });
    $('rr-save').hidden = !on;
  }
  if (rule) { $('f-used').textContent = rule.used; $('f-status').textContent = rule.status; }
  setEditable(canEdit);
  $('f-level').addEventListener('change', () => { refillModules(''); refillUsers(''); refreshLevel(); });
  $('f-system').addEventListener('change', () => { refillModules(''); refillUsers(''); refreshParent(); });
  ['f-metric', 'f-window', 'f-api', 'f-model'].forEach(x => $(x).addEventListener('change', refreshLevel));
  refreshLevel();

  $('rr-save').addEventListener('click', () => {
    const out = $('rr-output');
    const lv = $('f-level').value;
    const data = {
      level: lv,
      target: target(),
      metric: $('f-metric').value,
      window: $('f-window').value,
      threshold: Number($('f-threshold').value),
      action: $('f-action').value,
      note: $('f-note').value.trim()
    };
    if (!data.target) { out.textContent = '保存被拒绝：请选择对象。'; return; }
    if (!($('f-threshold').value !== '' && data.threshold >= 0)) { out.textContent = '保存被拒绝：阈值必须为不小于 0 的数字。'; return; }
    if (data.action.startsWith('熔断') && lv !== '模型') { out.textContent = '保存被拒绝：熔断只能设置在模型层，请改为拒绝请求或仅告警。'; return; }
    const dup = ROUTE_RULES.find(r => r.id !== (rule ? rule.id : '') && r.level === lv && r.target === data.target && r.metric === data.metric && r.window === data.window);
    if (dup) { out.textContent = '保存被拒绝：同层级、同对象、同指标、同窗口已有规则，请编辑原规则。'; return; }
    const p = findParent(lv, $('f-system').value, data.metric, data.window);
    if (p && data.threshold > p.threshold) { out.textContent = `保存被拒绝：阈值超过对接系统「${p.target}」的 ${ruleThreshold(p)}。`; return; }
    if (isNew) {
      const n = Math.max(0, ...ROUTE_RULES.map(r => Number(r.id.slice(1)))) + 1;
      ROUTE_RULES.push({ id: 'r' + n, ...data, used: '—', status: '运行中' });
    } else {
      Object.assign(rule, data);
    }
    saveRoutes();
    location.href = 'routing.html';
  });
})();
