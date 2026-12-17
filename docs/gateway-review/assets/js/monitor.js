(() => {
  const el = (id) => document.getElementById(id);
  const fmtTime = (d) => {
    const p = (n) => String(n).padStart(2, '0');
    return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  };
  const pct = (base, spread) => Math.max(1, Math.min(99, Math.round(base + (Math.random() * 2 - 1) * spread)));
  const n2 = (n) => (Math.round(n * 100) / 100).toFixed(2);

  function tick() {
    const now = new Date();
    const updated = el('m-updated');
    if (updated) updated.textContent = fmtTime(now);
    const pgTime = el('m-pg-time');
    if (pgTime) pgTime.textContent = fmtTime(now);
    const redisTime = el('m-redis-time');
    if (redisTime) redisTime.textContent = fmtTime(now);
    const cpu = el('m-cpu');
    if (cpu) cpu.textContent = pct(23, 6) + '%';
    const mem = el('m-mem');
    if (mem) mem.textContent = pct(61, 3) + '%';
    const load = el('m-load');
    if (load) load.textContent = n2(0.6 + Math.random() * 0.6);
    const p1 = el('m-p1cpu');
    if (p1) p1.textContent = pct(6, 4) + '%';
    const p2 = el('m-p2cpu');
    if (p2) p2.textContent = pct(3, 3) + '%';
    const pgLat = el('m-pg-lat');
    if (pgLat) pgLat.textContent = (2 + Math.floor(Math.random() * 4)) + ' ms';
    const redisLat = el('m-redis-lat');
    if (redisLat) redisLat.textContent = (1 + Math.floor(Math.random() * 2)) + ' ms';
  }

  tick();
  setInterval(tick, 5000);
})();
