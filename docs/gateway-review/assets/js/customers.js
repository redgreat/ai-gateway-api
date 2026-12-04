(() => {
  const tbody = document.querySelector('table[data-detail="客户详情"] tbody');
  const form = document.getElementById('customer-form');
  const dlg = document.getElementById('approve-dialog');
  let target = null;
  document.getElementById('new-customer').onclick = () => document.getElementById('customer-dialog').showModal();
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const tr = tbody.insertRow();
    tr.innerHTML = '<td></td><td></td><td></td><td>管理员开通</td><td><span class="status-warn">待审核</span></td><td>—</td><td>¥0.00</td><td>待开通</td><td><button type="button" class="key-open row-info">详情</button> <button type="button" class="key-open" data-approve>审核</button></td>';
    tr.cells[0].textContent = data.name;
    tr.cells[1].textContent = data.type;
    tr.cells[2].textContent = data.tier;
    tr.dataset.note = '管理员手动开通；通过审核后可充值并开通 Key。';
    document.getElementById('customer-dialog').close();
    form.reset();
    document.getElementById('customer-note').textContent = `已新增「${data.name}」（待审核）；示例仅展示在本页，不写入数据。`;
  });
  document.addEventListener('click', event => {
    const btn = event.target.closest('[data-approve]');
    if (!btn) return;
    target = btn.closest('tr');
    dlg.querySelector('b').textContent = target.cells[0].textContent;
    dlg.showModal();
  });
  dlg.querySelectorAll('[data-verdict]').forEach(btn => btn.addEventListener('click', () => {
    if (!target) return;
    const pass = btn.dataset.verdict === 'pass';
    target.cells[4].innerHTML = pass ? '企业认证通过' : '<span class="status-warn">已拒绝</span>';
    target.cells[7].textContent = pass ? '正常' : '已拒绝';
    const ops = target.cells[8];
    ops.querySelector('[data-approve]').remove();
    if (pass) ops.insertAdjacentHTML('beforeend', ' <a href="wallet.html">充值</a> · <a href="keys.html">Key</a>');
    target = null;
    dlg.close();
  }));
})();
