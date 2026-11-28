(() => {
  const form = document.getElementById('import-form');
  const tbody = [...document.querySelectorAll('table[data-detail]')][1].querySelector('tbody');
  document.getElementById('import-bill').onclick = () => document.getElementById('import-dialog').showModal();
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const tr = tbody.insertRow();
    tr.innerHTML = '<td></td><td></td><td>待核对</td><td>待核对</td><td>—</td><td><span class="status-warn">待核对</span></td><td><button type="button" class="key-open row-info">详情</button></td>';
    tr.cells[0].textContent = data.period.replace('-', '-') + ' / ' + data.vendor;
    tr.cells[1].textContent = data.ftype;
    tr.dataset.note = `经${data.way}导入；逐请求匹配或按账期分摊后更新差额。`;
    document.getElementById('import-dialog').close();
    form.reset();
  });
})();
