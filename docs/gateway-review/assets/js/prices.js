(() => {
  const rowsBody = by('policy-rows');
  const editable = () => ['财务', '平台管理员'].includes((by('ry-demo-role') || {}).value);
  const order = ['峰', '平', '谷'];
  const price = v => Number(v).toFixed(2);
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
      tr.insertCell().innerHTML = policy.status === '已发布' ? '<span class="ry-tag ry-tag--ok">已发布</span>' : '<span class="ry-tag ry-tag--muted">草稿</span>';
      const op = tr.insertCell();
      op.innerHTML = `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="price-policy.html?id=${policy.id}">${editable() ? '编辑' : '查看'}</a>`;
    });
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
