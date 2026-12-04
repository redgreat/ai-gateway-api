(() => {
  const form = document.getElementById('export-form');
  const out = form.querySelector('output');
  document.getElementById('export-usage').onclick = () => document.getElementById('export-dialog').showModal();
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    out.textContent = `已创建导出任务（${data.range} · ${data.fmt}），完成后在操作审计可查到本次导出记录。`;
  });
  const filters = ['u-system', 'u-module', 'u-user'].map(id => document.getElementById(id));
  const rows = [...document.querySelectorAll('#usage-rows tr')];
  function apply() {
    const [system, module, user] = filters.map(s => s.value);
    rows.forEach(r => {
      r.hidden = (system !== '全部' && r.dataset.system !== system) ||
        (module !== '全部' && (r.dataset.module || '未传') !== module) ||
        (user !== '全部' && r.dataset.user !== user);
    });
  }
  filters.forEach(s => s.addEventListener('change', apply));
})();
