(() => {
  const form = document.getElementById('export-form');
  const out = form.querySelector('output');
  document.getElementById('export-usage').onclick = () => document.getElementById('export-dialog').showModal();
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    out.textContent = `已创建导出任务（${data.range} · ${data.fmt}），完成后在操作审计可查到本次导出记录。`;
  });
})();
