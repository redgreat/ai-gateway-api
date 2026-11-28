(() => {
  const panels = [...document.querySelectorAll('[data-audit]')].map(panel => {
    const selects = [...panel.querySelectorAll('select[data-col]')];
    const rows = [...panel.querySelectorAll('tbody tr')];
    const summary = panel.querySelector('output');
    function apply() {
      let shown = 0;
      let denied = 0;
      rows.forEach(row => {
        const match = selects.every(select => select.value === '全部' || row.cells[+select.dataset.col].textContent === select.value);
        row.classList.toggle('filtered-out', !match);
        if (match && !row.hidden) {
          shown += 1;
          if (row.hasAttribute('data-denied')) denied += 1;
        }
      });
      summary.textContent = shown ? `共 ${shown} 条记录，其中拒绝 ${denied} 条。` : '没有匹配的审计记录。';
    }
    selects.forEach(select => select.addEventListener('change', apply));
    return apply;
  });
  document.addEventListener('demo-role-changed', () => panels.forEach(apply => apply()));
  panels.forEach(apply => apply());
})();
