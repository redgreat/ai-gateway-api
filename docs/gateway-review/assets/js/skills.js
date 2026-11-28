(() => {
  const form = document.getElementById('skill-form');
  const tbody = document.querySelector('table[data-detail] tbody');
  document.getElementById('new-skill').onclick = () => document.getElementById('skill-dialog').showModal();
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const tr = tbody.insertRow();
    tr.innerHTML = '<td></td><td></td><td></td><td>免费</td><td>草稿</td><td><button type="button" class="key-open row-info">详情</button></td>';
    tr.cells[0].textContent = data.title + ' / v1';
    tr.cells[1].textContent = data.exec + ' · ' + (data.deps || '依赖待登记');
    tr.cells[2].textContent = data.charge;
    tr.dataset.note = `编码 ${data.code}；依赖：${data.deps || '待登记'}；审核通过前不可被应用引用。`;
    document.getElementById('skill-dialog').close();
    form.reset();
  });
})();
