(() => {
  const tabs = [...document.querySelectorAll('.mcp-tabs [role="tab"]')];
  if (tabs.length) {
    function selectTab(tab) {
      tabs.forEach(item => {
        const selected = item === tab;
        item.setAttribute('aria-selected', String(selected));
        item.tabIndex = selected ? 0 : -1;
        document.getElementById(item.getAttribute('aria-controls')).hidden = !selected;
      });
    }
    tabs.forEach((tab, index) => {
      tab.addEventListener('click', () => selectTab(tab));
      tab.addEventListener('keydown', event => {
        let next;
        if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
        else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
        else if (event.key === 'Home') next = 0;
        else if (event.key === 'End') next = tabs.length - 1;
        else return;
        event.preventDefault();
        selectTab(tabs[next]);
        tabs[next].focus();
      });
    });
  }
  const form = document.getElementById('service-form');
  if (!form) return;
  const tbody = document.querySelector('table[data-detail] tbody');
  document.getElementById('new-service').onclick = () => document.getElementById('service-dialog').showModal();
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const tr = tbody.insertRow();
    tr.innerHTML = '<td><b></b><br><small></small></td><td></td><td>待登记</td><td>待配置</td><td><span class="status-warn">● 草稿</span></td><td><button type="button" class="key-open row-info">详情</button></td>';
    tr.cells[0].querySelector('b').textContent = data.title;
    tr.cells[0].querySelector('small').textContent = data.code;
    tr.cells[1].textContent = data.src + ' / ' + data.trans;
    tr.dataset.note = `端点 ${data.endpoint || '待补'}；凭据引用 ${data.cred || '待绑定'}；发现工具审核后方可发布。`;
    document.getElementById('service-dialog').close();
    form.reset();
  });
})();
