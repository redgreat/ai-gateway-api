(() => {
  const tbody = document.querySelector('table[data-detail="客户"] tbody');
  const form = document.getElementById('customer-form');
  document.getElementById('new-customer').onclick = () => document.getElementById('customer-dialog').showModal();
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const pick = document.getElementById('center-pick').value;
    if (!pick) return;
    const [centerId, code, name] = pick.split('|');
    const settle = new FormData(form).get('settle');
    const tr = tbody.insertRow(0);
    tr.dataset.note = '从客户中心纳入。Id ' + centerId + '。出账方式 ' + settle + '。';
    tr.innerHTML = '<td class="ry-code"></td><td class="ry-cellname"></td><td></td><td class="ry-code"></td><td><span class="ry-tag ry-tag--ok">已纳入</span></td><td><button type="button" class="ry-btn ry-btn--sm key-open row-info">详情</button></td>';
    tr.cells[0].textContent = code;
    tr.cells[1].textContent = name;
    tr.cells[2].textContent = settle;
    tr.cells[3].textContent = centerId;
    document.getElementById('center-pick').querySelector('option[value="' + pick + '"]').remove();
    document.getElementById('customer-dialog').close();
    form.reset();
    document.getElementById('customer-note').textContent = '已纳入「' + name + '」。企业专属 Key 到 API Key 签发页绑定这个客户。';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  });
  function apply() {
    const q = document.getElementById('cust-q').value.trim();
    const settle = document.getElementById('cust-settle').value;
    [...tbody.rows].forEach((row) => {
      const text = row.textContent;
      row.hidden = (q && !text.includes(q)) || (settle && row.cells[2].textContent !== settle);
    });
  }
  document.getElementById('cust-q').addEventListener('input', apply);
  document.getElementById('cust-settle').addEventListener('change', apply);
})();
