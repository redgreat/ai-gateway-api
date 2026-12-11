(() => {
  const rowsBody = by('policy-rows');
  const out = by('policy-out');
  const editable = () => ['财务', '平台管理员'].includes((by('ry-demo-role') || {}).value);
  const order = ['峰', '平', '谷'];
  const price = v => Number(v).toFixed(2);
  const TAG = { '已发布': 'ry-tag--ok', '草稿': 'ry-tag--muted', '已停用': 'ry-tag--warn' };
  function summary(policy, key) {
    const parts = {};
    policy.bands.forEach(b => { (parts[b.period] ||= b[key]); });
    return order.filter(p => p in parts).map(p => `${p} ${price(parts[p])}`).join(' / ');
  }
  function periodText(policy) {
    if (policy.bands.length === 1) return '全天统一';
    const peaks = policy.bands.filter(b => b.period === '峰');
    return '峰：' + [...new Set(peaks.map(b => `${b.start}–${b.end}`))].join('、') + '；其余为谷';
  }
  // 状态操作：停用前检查是否有模型正在使用；草稿可删除；已停用可重新发布
  function act(policy, action) {
    const err = policyTransitionError(policy, action === 'disable' ? '已停用' : action === 'publish' ? '已发布' : policy.status);
    if (err) { out.textContent = err; return; }
    if (action === 'delete') {
      if (policy.status !== '草稿') { out.textContent = `「${policy.name}」已发布过，不能删除；请改为停用。`; return; }
      PRICE_POLICIES.splice(PRICE_POLICIES.indexOf(policy), 1);
      out.textContent = `已删除草稿「${policy.name}」。`;
    } else {
      policy.status = action === 'disable' ? '已停用' : '已发布';
      out.textContent = action === 'disable'
        ? `「${policy.name}」已停用：模型页不可再选择；历史费用不变。`
        : `「${policy.name}」已发布：模型页可选择。`;
    }
    savePricePolicies();
    render();
  }
  function render() {
    rowsBody.replaceChildren();
    PRICE_POLICIES.forEach(policy => {
      const tr = rowsBody.insertRow();
      tr.insertCell().innerHTML = `<a class="ry-cellname" href="price-policy.html?id=${policy.id}">${policy.name}</a>`;
      tr.insertCell().textContent = '按 Token';
      tr.insertCell().textContent = periodText(policy);
      tr.insertCell().textContent = summary(policy, 'input');
      tr.insertCell().textContent = summary(policy, 'output');
      tr.insertCell().textContent = policy.models.length ? policy.models.join('、') : '未绑定';
      tr.insertCell().innerHTML = `<span class="ry-tag ${TAG[policy.status] || 'ry-tag--muted'}">${policy.status}</span>`;
      const op = tr.insertCell();
      op.innerHTML = `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="price-policy.html?id=${policy.id}">${editable() ? '编辑' : '查看'}</a>`;
      if (!editable()) return;
      const btn = (text, action, title) => {
        const b = document.createElement('button');
        b.type = 'button'; b.className = 'ry-btn ry-btn--sm ry-btn--ghost'; b.textContent = text; if (title) b.title = title;
        b.addEventListener('click', () => act(policy, action));
        op.append(' ', b);
      };
      if (policy.status === '已发布') btn('停用', 'disable', policy.models.length ? `有 ${policy.models.length} 个模型正在使用，需先换策略` : '');
      if (policy.status === '已停用') btn('重新发布', 'publish');
      if (policy.status === '草稿') { btn('发布', 'publish'); btn('删除', 'delete'); }
    });
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
