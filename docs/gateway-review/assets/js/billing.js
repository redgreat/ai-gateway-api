(() => {
  const form = document.getElementById('import-form');
  const tbody = document.querySelector('table[data-detail="渠道月结"] tbody');
  document.getElementById('import-bill').onclick = () => document.getElementById('import-dialog').showModal();
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const tr = tbody.insertRow(0);
    tr.dataset.note = '经' + data.way + '导入，尚未和网关计量成本比对。';
    tr.innerHTML = '<td></td><td></td><td>待导入</td><td>待核对</td><td>待核对</td><td>—</td><td><span class="ry-tag ry-tag--warn">待确认</span></td><td><button type="button" class="ry-btn ry-btn--sm key-open row-info">详情</button></td>';
    tr.cells[0].textContent = data.period;
    tr.cells[1].textContent = data.vendor;
    document.getElementById('import-dialog').close();
    form.reset();
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  });
  function apply() {
    const vendor = document.getElementById('bill-vendor').value;
    const period = document.getElementById('bill-period').value;
    [...tbody.rows].forEach((row) => {
      row.hidden = (period && row.cells[0].textContent !== period) || (vendor && row.cells[1].textContent !== vendor);
    });
  }
  document.getElementById('bill-vendor').addEventListener('change', apply);
  document.getElementById('bill-period').addEventListener('change', apply);
})();
