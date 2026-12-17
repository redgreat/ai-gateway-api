// 预警规则（示例数据，保存写入 sessionStorage）。
// 指标×维度×窗口×阈值 + 冷却 + 预警对象多选；兼容矩阵：次数类无渠道维度，率类全维度。
const ruleDefaults = [
  { id: 'ar1', name: '全局上游失败率告警', metric: 'UPSTREAM_ERROR_RATE', scope: 'GLOBAL', target: '', window: 10, threshold: 20, cooldown: 30, senders: ['as1'], status: '启用', remark: '失败率超 20% 且样本 ≥20' },
  { id: 'ar2', name: 'gpt-4o 熔断告警', metric: 'CIRCUIT_HIT', scope: 'ALIAS', target: 'gpt-4o', window: 5, threshold: 3, cooldown: 30, senders: ['as1'], status: '启用', remark: '' },
  { id: 'ar3', name: 'CRM 费用超限提醒', metric: 'COST_LIMIT_HIT', scope: 'SYSTEM', target: 'crm', window: 30, threshold: 5, cooldown: 60, senders: ['as1', 'as2'], status: '停用', remark: '应用负责人要求暂停' }
];
const METRICS = {
  LIMIT_HIT: { label: '限流命中次数', unit: '次', rate: false, scopes: ['GLOBAL', 'ALIAS', 'SYSTEM'] },
  COST_LIMIT_HIT: { label: '费用超限次数', unit: '次', rate: false, scopes: ['GLOBAL', 'ALIAS', 'SYSTEM'] },
  CIRCUIT_HIT: { label: '熔断命中次数', unit: '次', rate: false, scopes: ['GLOBAL', 'ALIAS', 'SYSTEM'] },
  UPSTREAM_ERROR_RATE: { label: '上游失败率（%）', unit: '%', rate: true, scopes: ['GLOBAL', 'ALIAS', 'CHANNEL', 'SYSTEM'] },
  UPSTREAM_TIMEOUT_RATE: { label: '上游超时率（%）', unit: '%', rate: true, scopes: ['GLOBAL', 'ALIAS', 'CHANNEL', 'SYSTEM'] },
  ALERT_RULE_HIT: { label: '用量告警触达次数', unit: '次', rate: false, scopes: ['GLOBAL', 'ALIAS', 'SYSTEM'] }
};
const SCOPES = { GLOBAL: '全局', ALIAS: '模型', CHANNEL: '渠道', SYSTEM: '系统' };
const SCOPE_TARGETS = {
  ALIAS: ['gpt-4o', 'gpt-4o-mini', 'vision-default', 'chat-default'],
  CHANNEL: ['Azure OpenAI 东', '阿里云百炼', 'AWS Bedrock'],
  SYSTEM: ['crm', 'workbuddy', 'bi-platform']
};
const readRuleStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.ALERT_RULES = readRuleStore('gw-alert-rules-v1', ruleDefaults);
window.saveRules = () => sessionStorage.setItem('gw-alert-rules-v1', JSON.stringify(ALERT_RULES));

(() => {
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const by = id => document.getElementById(id);
  const body = by('rule-rows');
  const dlg = by('rule-dlg');
  const form = by('rule-form');
  const metricSel = by('rule-metric');
  const scopeSel = by('rule-scope');
  const targetWrap = by('rule-target-wrap');
  const targetSel = by('rule-target');
  const sendersSel = by('rule-senders');
  const thresholdUnit = by('rule-threshold-unit');
  const senders = () => (window.ALERT_SENDERS || []);
  let editingId = null;

  function senderNames(ids) {
    return (ids || []).map(id => {
      const s = senders().find(x => x.id === id);
      return s ? s.name : id;
    }).join('、') || '—';
  }
  function condText(row) {
    const m = METRICS[row.metric];
    return m.rate
      ? `${row.window} 分钟 ≥${row.threshold}%`
      : `${row.window} 分钟 ≥${row.threshold} 次`;
  }
  function targetText(row) {
    return row.scope === 'GLOBAL' ? '全局' : `${SCOPES[row.scope]}·${row.target}`;
  }

  function render() {
    body.replaceChildren();
    ALERT_RULES.forEach(row => {
      const tr = body.insertRow();
      tr.innerHTML =
        `<td class="ry-cellname">${esc(row.name)}</td>` +
        `<td>${esc(METRICS[row.metric].label)}</td>` +
        `<td>${esc(targetText(row))}</td>` +
        `<td>${esc(condText(row))}<br><small class="ry-hint">冷却 ${esc(row.cooldown)} 分钟</small></td>` +
        `<td>${esc(senderNames(row.senders))}</td>` +
        `<td><span class="ry-tag ${row.status === '启用' ? 'ry-tag--ok' : 'ry-tag--muted'}">${esc(row.status)}</span></td>` +
        `<td><button type="button" class="ry-btn ry-btn--sm ry-btn--ghost" data-edit="${esc(row.id)}">编辑</button></td>`;
    });
    if (!body.rows.length) body.innerHTML = '<tr><td colspan="7" class="ry-hint">暂无预警规则。</td></tr>';
    body.querySelectorAll('[data-edit]').forEach(btn => btn.addEventListener('click', () => openEdit(btn.dataset.edit)));
  }

  // 指标×维度联动：次数类禁用渠道；率类阈值单位 %
  function syncMetricScope() {
    const m = METRICS[metricSel.value];
    const allowed = m.scopes;
    Array.from(scopeSel.options).forEach(opt => {
      opt.disabled = !allowed.includes(opt.value);
    });
    if (!allowed.includes(scopeSel.value)) scopeSel.value = allowed[0];
    thresholdUnit.textContent = m.rate ? '%（样本量 ≥20 才评估）' : '次';
    syncTarget();
  }
  function syncTarget() {
    const scope = scopeSel.value;
    targetWrap.style.display = scope === 'GLOBAL' ? 'none' : '';
    targetSel.replaceChildren();
    (SCOPE_TARGETS[scope] || []).forEach(v => {
      const opt = document.createElement('option');
      opt.value = v;
      opt.textContent = v;
      targetSel.appendChild(opt);
    });
  }
  function syncSenders(selected) {
    sendersSel.replaceChildren();
    senders().forEach(s => {
      const opt = document.createElement('option');
      opt.value = s.id;
      opt.textContent = `${s.name}${s.status === '停用' ? '（停用）' : ''}`;
      if ((selected || []).includes(s.id)) opt.selected = true;
      sendersSel.appendChild(opt);
    });
  }

  function openEdit(id) {
    editingId = id || null;
    const row = id ? ALERT_RULES.find(x => x.id === id) : null;
    by('rule-dlg-title').textContent = row ? '编辑预警规则' : '新增预警规则';
    form.reset();
    form.name.value = row ? row.name : '';
    form.metric.value = row ? row.metric : 'LIMIT_HIT';
    form.scope.value = row ? row.scope : 'GLOBAL';
    form.window.value = row ? String(row.window) : '10';
    form.threshold.value = row ? row.threshold : 10;
    form.cooldown.value = row ? row.cooldown : 30;
    form.status.value = row ? row.status : '启用';
    form.remark.value = row ? (row.remark || '') : '';
    syncMetricScope();
    if (row && row.target) targetSel.value = row.target;
    syncSenders(row ? row.senders : []);
    dlg.showModal();
  }

  metricSel.addEventListener('change', syncMetricScope);
  scopeSel.addEventListener('change', syncTarget);
  by('rule-add').addEventListener('click', () => openEdit(null));
  form.addEventListener('submit', e => {
    e.preventDefault();
    const m = METRICS[form.metric.value];
    if (!m.scopes.includes(form.scope.value)) {
      alert('该指标不支持所选维度（兼容矩阵见页面标签 02）');
      return;
    }
    const picked = Array.from(sendersSel.selectedOptions).map(o => o.value);
    if (!picked.length) {
      alert('预警对象至少选择一个');
      return;
    }
    const values = {
      name: form.name.value.trim(),
      metric: form.metric.value,
      scope: form.scope.value,
      target: form.scope.value === 'GLOBAL' ? '' : targetSel.value,
      window: Number(form.window.value),
      threshold: Number(form.threshold.value),
      cooldown: Number(form.cooldown.value),
      senders: picked,
      status: form.status.value,
      remark: form.remark.value.trim()
    };
    if (editingId) {
      Object.assign(ALERT_RULES.find(x => x.id === editingId), values);
    } else {
      values.id = `ar${Date.now() % 100000}`;
      ALERT_RULES.push(values);
    }
    saveRules();
    dlg.close();
    render();
  });

  render();
})();
