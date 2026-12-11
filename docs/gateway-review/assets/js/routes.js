(() => {
  const body = by('model-rows');
  const out = by('model-out');
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const TAG = { '已发布': 'ry-tag--ok', '草稿': 'ry-tag--muted', '已停用': 'ry-tag--warn' };
  const admin = () => (by('ry-demo-role') || {}).value === '平台管理员';

  function act(m, next) {
    const err = modelTransitionError(m, next);
    if (err) { out.textContent = err; return; }
    m.status = next;
    saveModels();
    out.textContent = `「${m.alias}」已${next === '已发布' ? '发布' : '停用'}。`;
    render();
  }
  function remove(m) {
    if (m.status !== '草稿') { out.textContent = '只有草稿可以删除；已发布过的别名请改为停用。'; return; }
    MODELS.splice(MODELS.indexOf(m), 1);
    saveModels();
    out.textContent = `已删除草稿「${m.alias}」。`;
    render();
  }
  // 当前生效：按优先级取第一个可调度候选
  function activeHtml(m) {
    if (!m.chain.length) return '<span class="ry-hint">未配置候选</span>';
    const sorted = [...m.chain].sort((a, b) => a.rank - b.rank);
    const live = sorted.find(c => candidateAvailable(c.vendor));
    const count = m.chain.length > 1 ? `<span class="ry-tag ry-tag--brand" style="margin-left:4px">候选链 · ${m.chain.length}</span>` : '<span class="ry-tag" style="margin-left:4px">单候选</span>';
    return (live ? `<span class="ry-tag ry-tag--ok">${esc(live.vendor)}</span>` : '<span class="ry-tag ry-tag--warn">无可用候选</span>') + count;
  }

  function render() {
    body.replaceChildren();
    MODELS.forEach(m => {
      const p = (window.PRICE_POLICIES || []).find(x => x.id === m.policy);
      const rules = (window.ROUTE_RULES || []).filter(r => r.level === '模型' && r.target === m.alias).length;
      const tr = body.insertRow();
      tr.innerHTML =
        `<td class="ry-cellname">${esc(m.alias)}</td><td>${activeHtml(m)}</td>` +
        `<td>${p ? esc(p.name) + (p.status !== '已发布' ? ` <span class="ry-tag ry-tag--warn">${esc(p.status)}</span>` : '') : '<span class="ry-hint">未选择</span>'}</td>` +
        `<td>${rules ? `<a href="routing.html">${rules} 条</a>` : '<span class="ry-hint">0 条</span>'}</td>` +
        `<td><span class="ry-tag ${TAG[m.status]}">${esc(m.status)}</span></td><td></td>`;
      const ops = tr.cells[5];
      ops.innerHTML = `<a class="ry-btn ry-btn--sm" href="model-detail.html?alias=${encodeURIComponent(m.alias)}&mode=view">详情</a> ` +
        `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="model-detail.html?alias=${encodeURIComponent(m.alias)}&mode=edit" data-demo-roles="平台管理员">编辑</a> `;
      if (admin()) {
        const mk = (label, fn, title) => { const b = document.createElement('button'); b.type = 'button'; b.className = 'ry-btn ry-btn--sm ry-btn--ghost'; b.textContent = label; if (title) b.title = title; b.onclick = fn; b.style.marginLeft = '4px'; return b; };
        if (m.status === '已发布') ops.append(mk('停用', () => act(m, '已停用'), '停用后所有模型转发 Key 都不能再调该别名'));
        else if (m.status === '已停用') ops.append(mk('重新发布', () => act(m, '已发布')));
        else { ops.append(mk('发布', () => act(m, '已发布'))); ops.append(mk('删除', () => remove(m))); }
      }
    });
    if (!body.rows.length) body.innerHTML = '<tr><td colspan="6" class="ry-hint">暂无模型别名。</td></tr>';
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
