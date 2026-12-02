(() => {
  // 轻量版"页面说明 + 局部规则黄色标签"交互，参考 CRM 原型全局交互规范第 3~4 节。
  // 不依赖 CRM 的 RY 框架，仅做本页所需的开合与定位。

  function closeAllPop() {
    document.querySelectorAll('.pcn-pop').forEach(p => p.remove());
  }

  function openPop(trigger, html) {
    closeAllPop();
    const pop = document.createElement('div');
    pop.className = 'pcn-pop';
    pop.innerHTML = html;
    document.body.appendChild(pop);
    const rect = trigger.getBoundingClientRect();
    const popRect = pop.getBoundingClientRect();
    let top = rect.bottom + 8;
    let left = rect.left;
    if (left + popRect.width > window.innerWidth - 12) left = window.innerWidth - popRect.width - 12;
    if (top + popRect.height > window.innerHeight - 12) top = rect.top - popRect.height - 8;
    pop.style.top = Math.max(8, top) + 'px';
    pop.style.left = Math.max(8, left) + 'px';
    setTimeout(() => {
      document.addEventListener('click', onOutside, { once: true, capture: true });
    }, 0);
    function onOutside(e) {
      if (!pop.contains(e.target) && e.target !== trigger) pop.remove();
      else if (e.target === trigger) { /* toggled by click handler below */ }
    }
  }

  document.addEventListener('click', (e) => {
    const closeBtn = e.target.closest('.pcn-panel-close');
    if (closeBtn) {
      e.stopPropagation();
      const panel = closeBtn.closest('.pcn-panel');
      if (panel) panel.hidden = true;
      return;
    }
    const tag = e.target.closest('.pcn-tag');
    if (tag) {
      e.stopPropagation();
      const key = tag.dataset.pcnTag;
      const data = (window.PCN_TAGS || {})[key];
      if (!data) return;
      openPop(tag, '<p><b>' + data.title + '</b></p><p>' + data.body + '</p>');
      return;
    }
    const trigger = e.target.closest('#ry-page-notes-trigger, .pcn-trigger');
    if (trigger) {
      e.stopPropagation();
      togglePanel();
      return;
    }
    if (!e.target.closest('.pcn-panel')) closeAllPop();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    const panel = document.querySelector('.pcn-panel');
    if (panel && !panel.hidden) panel.hidden = true;
    closeAllPop();
  });

  function togglePanel() {
    let panel = document.querySelector('.pcn-panel');
    if (panel) { panel.hidden = !panel.hidden; return; }
    const data = window.PCN_PAGE;
    if (!data) return;
    panel = document.createElement('div');
    panel.className = 'pcn-panel';
    panel.innerHTML =
      '<div class="pcn-panel__head"><h2>页面说明</h2><button type="button" class="pcn-panel-close" aria-label="关闭页面说明">×</button></div>' +
      '<table class="pcn-table"><thead><tr><th>页面编号</th><th>适用端</th><th>依据</th></tr></thead>' +
      '<tbody><tr><td>' + data.id + '</td><td>' + data.scope + '</td><td>' + data.ref + '</td></tr></tbody></table>' +
      '<p class="pcn-footnote ry-hint">覆盖范围：' + data.coverage + '</p>' +
      (data.sections || []).map(s => '<div class="pcn-section"><h3>' + s.title + '</h3><p>' + s.body + '</p></div>').join('') +
      '<div class="pcn-panel-foot"><button type="button" class="ry-btn pcn-panel-close">关闭</button></div>';
    document.body.appendChild(panel);
  }
})();
