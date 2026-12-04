(() => {
  const q = new URLSearchParams(location.search);
  const kill = q.get('id') ? ROUTE_KILLS.find(k => k.id === q.get('id')) : null;
  const $ = id => document.getElementById(id);
  const levels = ['对接系统', '模块', '人员'];
  levels.forEach(l => $('k-level').add(new Option(l, l)));

  $('k-level').value = kill ? kill.level : (q.get('level') || '人员');
  $('k-target').value = kill ? kill.target : (q.get('target') || '');
  $('kl-h1').textContent = kill ? '恢复 · ' + kill.target : '立即关停';
  $('kl-title').textContent = kill ? '关停记录 · ' + kill.target : '立即关停';

  if (kill) {
    document.querySelectorAll('[data-existing]').forEach(tr => { tr.hidden = false; });
    $('k-status').textContent = `已关停 · ${kill.at} · 原因：${kill.reason}`;
    ['k-level', 'k-target', 'k-reason'].forEach(x => { $(x).disabled = true; });
    $('k-save').textContent = '恢复';
  }

  $('k-save').addEventListener('click', () => {
    const out = $('k-output');
    if (kill) {
      kill.status = '已恢复';
      saveRoutes();
      location.href = 'routing.html';
      return;
    }
    const target = $('k-target').value.trim();
    const reason = $('k-reason').value.trim();
    if (!target) { out.textContent = '关停被拒绝：对象必填。'; return; }
    if (!reason) { out.textContent = '关停被拒绝：关停原因必填。'; return; }
    const now = new Date();
    const at = `${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')} ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
    const n = Math.max(0, ...ROUTE_KILLS.map(k => Number(k.id.slice(1)))) + 1;
    ROUTE_KILLS.push({ id: 'k' + n, level: $('k-level').value, target, reason, at, status: '已关停' });
    saveRoutes();
    location.href = 'routing.html';
  });
})();
