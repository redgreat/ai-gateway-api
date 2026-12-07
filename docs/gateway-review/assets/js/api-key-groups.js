(() => {
  const body = by('grp-rows');
  const out = by('grp-out');
  const editable = () => (by('ry-demo-role') || {}).value === '平台管理员';
  function act(g, next) {
    const err = groupTransitionError(g, next);
    if (err) { out.textContent = err; return; }
    g.status = next;
    saveKeys();
    out.textContent = `分组「${g.name}」已${next}${next === '停用' ? '，新 Key 不能再选择该分组' : ''}。`;
    render();
  }
  function remove(g) {
    const n = keyCountOfGroup(g.name);
    if (n) { out.textContent = `不能删除「${g.name}」：仍有 ${n} 把 Key 关联。`; return; }
    if (g.status !== '停用') { out.textContent = '请先停用分组再删除。'; return; }
    KEY_GROUPS.splice(KEY_GROUPS.indexOf(g), 1);
    saveKeys();
    out.textContent = `已删除分组「${g.name}」。`;
    render();
  }
  function render() {
    body.replaceChildren();
    KEY_GROUPS.forEach(g => {
      const n = keyCountOfGroup(g.name);
      const tr = body.insertRow();
      tr.insertCell().innerHTML = `<a class="ry-cellname" href="api-key-group-detail.html?id=${g.id}&mode=view">${g.name}</a>`;
      tr.insertCell().textContent = g.type;
      tr.insertCell().textContent = g.resources.join('、');
      tr.insertCell().textContent = g.base.toFixed(1) + '×';
      tr.insertCell().textContent = g.special.length ? g.special.map(x => `${x.res} ${x.ratio.toFixed(1)}×`).join('；') : '无';
      tr.insertCell().textContent = g.order;
      tr.insertCell().textContent = n;
      tr.insertCell().innerHTML = g.status === '启用' ? '<span class="ry-tag ry-tag--ok">启用</span>' : '<span class="ry-tag ry-tag--warn">停用</span>';
      const ops = tr.insertCell();
      ops.innerHTML = `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-group-detail.html?id=${g.id}&mode=view">详情</a> ` +
        `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-group-detail.html?id=${g.id}&mode=edit" data-demo-roles="平台管理员">编辑</a> `;
      if (editable()) {
        const mk = (label, fn, title) => { const b = document.createElement('button'); b.type = 'button'; b.className = 'ry-btn ry-btn--sm ry-btn--ghost'; b.textContent = label; if (title) b.title = title; b.onclick = fn; b.style.marginLeft = '4px'; return b; };
        if (g.status === '启用') ops.append(mk('停用', () => act(g, '停用'), n ? `${n} 把 Key 关联，停用前须先更换` : '无 Key 关联'));
        else { ops.append(mk('启用', () => act(g, '启用'))); ops.append(mk('删除', () => remove(g))); }
      }
    });
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
