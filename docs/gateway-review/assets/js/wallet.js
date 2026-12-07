(() => {
  const tbody = document.querySelector('table[data-detail="费用流水"] tbody');
  const form = document.getElementById('order-form');
  let seq = 1130;
  document.getElementById('new-order').onclick = () => document.getElementById('order-dialog').showModal();
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const tr = tbody.insertRow(0);
    tr.dataset.note = '人工充值，复核人 ' + data.reviewer + '。渠道 ' + data.channel + '。';
    tr.innerHTML = '<td>刚刚</td><td></td><td>充值</td><td></td><td></td><td><span class="ry-tag ry-tag--warn">待复核</span></td><td><button type="button" class="ry-btn ry-btn--sm key-open row-info">详情</button></td>';
    tr.cells[1].textContent = 'R2026-' + (++seq);
    tr.cells[3].textContent = data.customer;
    tr.cells[4].textContent = '+¥' + Number(data.amount).toFixed(2);
    document.getElementById('order-dialog').close();
    form.reset();
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  });
  const check = document.getElementById('order-check');
  document.addEventListener('click', (event) => {
    if (event.target.closest('[data-check]')) check.showModal();
  });
  check.querySelectorAll('[data-check-result]').forEach((btn) => btn.addEventListener('click', () => {
    if (btn.dataset.checkResult === 'manual') {
      const row = document.querySelector('[data-check]').closest('tr');
      row.cells[5].innerHTML = '<span class="ry-tag ry-tag--warn">待复核</span>';
      row.querySelector('[data-check]').remove();
      row.dataset.note = '已转人工补单。客户仍是嘉兴市禾众汽车服务有限公司。';
    }
    check.close();
  }));
  const refund = document.getElementById('refund-dialog');
  let refundRow = null;
  document.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-refund]');
    if (!btn) return;
    refundRow = btn.closest('tr');
    refund.showModal();
  });
  refund.querySelectorAll('[data-refund-verdict]').forEach((btn) => btn.addEventListener('click', () => {
    if (!refundRow) return;
    const pass = btn.dataset.refundVerdict === 'pass';
    refundRow.cells[5].textContent = pass ? '已冲正' : '已驳回';
    const action = refundRow.querySelector('[data-refund]');
    if (action) action.remove();
    refundRow = null;
    refund.close();
  }));
  function apply() {
    const type = document.getElementById('fee-type').value;
    const cust = document.getElementById('fee-cust').value;
    [...tbody.rows].forEach((row) => {
      row.hidden = (type && row.cells[2].textContent !== type) || (cust && row.cells[3].textContent !== cust);
    });
  }
  document.getElementById('fee-type').addEventListener('change', apply);
  document.getElementById('fee-cust').addEventListener('change', apply);
})();
