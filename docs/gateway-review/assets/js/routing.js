(() => {
  const esc = text => String(text).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const link = (href, text, cls = 'ry-btn ry-btn--sm ry-btn--ghost') => `<a class="${cls}" href="${href}">${text}</a>`;

  function render() {
    ROUTE_LEVELS.forEach(level => {
      const section = document.querySelector(`[data-level="${level}"]`);
      if (!section) return;
      const body = section.querySelector('.rule-body');
      body.replaceChildren();
      ROUTE_RULES.filter(r => r.level === level).forEach(r => {
        const tr = body.insertRow();
        const cls = r.status === '运行中' ? 'ry-tag--ok' : 'ry-tag--warn';
        tr.innerHTML =
          `<td class="ry-cellname"><a href="routing-rule.html?id=${r.id}&mode=view">${esc(r.target)}</a></td>` +
          `<td>${esc(r.metric)}</td><td>${esc(r.window)}</td><td>${esc(ruleThreshold(r))}</td><td>${esc(r.action)}</td>` +
          `<td>${esc(r.used)}</td><td><span class="ry-tag ${cls}">${esc(r.status)}</span></td>` +
          `<td>${link(`routing-rule.html?id=${r.id}&mode=edit`, '编辑')} ` +
          `${link(`routing-kill.html?level=${encodeURIComponent(level)}&target=${encodeURIComponent(r.target)}`, '立即关停')}</td>`;
      });
      if (level === '人员') {
        ROUTE_KILLS.filter(k => k.level === level && k.status === '已关停').forEach(k => {
          const tr = body.insertRow();
          tr.innerHTML =
            `<td class="ry-cellname">${esc(k.target)}</td><td>立即关停</td><td>—</td><td>—</td>` +
            `<td>人工关停（原因：${esc(k.reason)}）</td><td>—</td>` +
            `<td><span class="ry-tag ry-tag--warn">已关停 · ${esc(k.at)}</span></td>` +
            `<td>${link(`routing-kill.html?id=${k.id}`, '恢复')}</td>`;
        });
      }
    });
  }

  // 生效上限试算：所有下拉项来自模型别名、系统登记、日志模块与使用人、API 目录
  const sel = {
    model: by('t-model'), system: by('t-system'), module: by('t-module'), user: by('t-user'), api: by('t-api')
  };
  const fill = (el, items, first) => {
    el.replaceChildren();
    if (first) el.add(new Option(first, ''));
    items.forEach(([text, value]) => el.add(new Option(text, value)));
  };
  const models = [...new Set(['chat-default', 'vision-default', ...ROUTE_RULES.filter(r => r.level === '模型').map(r => r.target)])];
  fill(sel.model, models.map(m => [m, m]), '不选模型');
  const PERSONAL = '__personal__';
  fill(sel.system, [...SYSTEMS.map(s => [`${s.name}（${s.code}）`, s.name]), ['个人 Key（绑定员工）', PERSONAL]], '不选系统');
  fill(sel.api, APIS.map(a => [a.name, a.name]), '不选 API');
  function refillDeps() {
    if (sel.system.value === PERSONAL) {
      fill(sel.module, [], '个人 Key 无模块');
      fill(sel.user, [...new Set(API_KEYS.filter(k => k.owner.kind === '个人').map(k => k.owner.name))].map(u => [u, u]), '不选员工');
      return;
    }
    const s = systemByName(sel.system.value);
    const code = s ? s.code : '';
    fill(sel.module, (SYSTEM_MODULES[code] || []).map(m => [m.module + (m.registered ? '' : '（未登记）'), m.module]), '不选模块');
    fill(sel.user, systemUsers(code).map(u => [u.user, u.user]), '不选使用人');
  }
  sel.system.addEventListener('change', refillDeps);
  refillDeps();

  const num = v => Number(String(v).replace(/[^\d.]/g, '')) || 0;
  function trial() {
    const pick = { model: sel.model.value, sys: sel.system.value, mod: sel.module.value, user: sel.user.value, api: sel.api.value };
    const personal = pick.sys === PERSONAL;
    const layers = [
      ['模型层', r => r.level === '模型' && pick.model && r.target === pick.model],
      ['对接系统层', r => r.level === '对接系统' && pick.sys && !personal && r.target === pick.sys],
      ['模块层', r => r.level === '模块' && pick.sys && !personal && pick.mod && r.target === `${pick.sys} · ${pick.mod}`],
      ['人员层', r => r.level === '人员' && pick.sys && pick.user && r.target === (personal ? `${pick.user}（个人 Key）` : `${pick.sys} · ${pick.user}`)],
      ['API 层', r => r.level === 'API' && pick.api && r.target === pick.api]
    ];
    const hits = layers.flatMap(([name, match]) => ROUTE_RULES.filter(match).map(r => ({ layer: name, r })));
    const body = by('try-body');
    body.replaceChildren();
    if (!hits.length) {
      by('try-result').textContent = '所选对象没有任何路由规则，按网关默认限额处理。';
      return;
    }
    const groups = {};
    hits.forEach(h => { const key = h.r.metric + ' · ' + h.r.window; (groups[key] ||= []).push(h); });
    let refused = false;
    Object.entries(groups).forEach(([key, items]) => {
      const tr = body.insertRow();
      const [metric, window] = key.split(' · ');
      const strictest = items.reduce((a, b) => (b.r.threshold < a.r.threshold ? b : a));
      const used = num(strictest.r.used);
      const over = used >= strictest.r.threshold;
      if (over) refused = true;
      tr.insertCell().textContent = `${metric}（${window}）`;
      layers.forEach(([name]) => {
        const hit = items.find(h => h.layer === name);
        tr.insertCell().textContent = hit ? ruleThreshold(hit.r) : '—';
      });
      tr.insertCell().textContent = ruleThreshold(strictest.r);
      tr.insertCell().textContent = strictest.r.used;
      tr.insertCell().innerHTML = over ? '<span class="ry-tag ry-tag--warn">拒绝</span>' : '<span class="ry-tag ry-tag--ok">通过</span>';
    });
    by('try-result').textContent = refused
      ? '试算结果：拒绝 · 至少一项已达到生效上限（取各层最严值）；执行端仍按实际参数二次校验。'
      : '试算结果：通过 · 各层当前用量均低于生效上限。';
  }

  by('try-run').addEventListener('click', trial);
  render();
})();
