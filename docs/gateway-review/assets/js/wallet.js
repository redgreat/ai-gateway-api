(() => {
  const order = document.getElementById('order');
  const result = document.getElementById('wallet-result');
  document.getElementById('notify').addEventListener('click', () => {
    result.textContent = order.value === 'paid'
      ? '通知已验签，但订单 R2026-1101 已入账；按幂等键忽略，余额不变。'
      : '通知金额与订单 R2026-1120 不一致；不入账，订单转入待核对。';
  });
  const tbody = document.querySelector('table[data-detail="充值订单"] tbody');
  let seq = 1130;
  const form = document.getElementById('order-form');
  document.getElementById('new-order').onclick = () => document.getElementById('order-dialog').showModal();
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const tr = tbody.insertRow(0);
    tr.innerHTML = '<td></td><td></td><td></td><td></td><td>人工补单</td><td><span class="status-warn">待复核</span></td><td><button type="button" class="key-open row-info">详情</button></td>';
    tr.cells[0].textContent = 'R2026-' + (++seq);
    tr.cells[1].textContent = data.customer;
    tr.cells[2].textContent = data.channel;
    tr.cells[3].textContent = '¥' + Number(data.amount).toFixed(2);
    tr.dataset.note = `人工补单 · 复核人 ${data.reviewer}；双人审批通过后入账。`;
    document.getElementById('order-dialog').close();
    form.reset();
  });
  const check = document.getElementById('order-check');
  document.addEventListener('click', event => {
    if (event.target.closest('[data-check]')) check.showModal();
  });
  check.querySelectorAll('[data-check-result]').forEach(btn => btn.addEventListener('click', () => {
    if (btn.dataset.checkResult === 'manual') {
      const row = document.querySelector('[data-check]').closest('tr');
      row.cells[5].innerHTML = '<span class="status-warn">待复核</span>';
      row.cells[4].textContent = '人工补单';
      row.querySelector('[data-check]').remove();
      row.dataset.note = '已转人工补单，待双人审批；原订单金额仍保留待核对。';
    }
    check.close();
  }));
  const refund = document.getElementById('refund-dialog');
  let refundRow = null;
  document.addEventListener('click', event => {
    const btn = event.target.closest('[data-refund]');
    if (!btn) return;
    refundRow = btn.closest('tr');
    refund.showModal();
  });
  refund.querySelectorAll('[data-refund-verdict]').forEach(btn => btn.addEventListener('click', () => {
    if (!refundRow) return;
    const pass = btn.dataset.refundVerdict === 'pass';
    refundRow.cells[4].textContent = pass ? '已审批' : '已驳回';
    refundRow.cells[5].textContent = pass ? '已冲正' : '已驳回';
    refundRow.querySelector('[data-refund]').remove();
    refundRow = null;
    refund.close();
  }));
})();
