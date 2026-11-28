(() => {
  const type = document.getElementById('price-type');
  const audience = document.getElementById('price-audience');
  const rows = [...document.querySelectorAll('#price-rows tr')];
  function filter() {
    rows.forEach(row => {
      row.hidden = (type.value !== 'all' && row.dataset.type !== type.value) ||
        (audience.value !== 'all' && row.dataset.audience !== audience.value);
    });
    document.getElementById('price-empty').hidden = rows.some(row => !row.hidden);
  }
  type.addEventListener('change', filter);
  audience.addEventListener('change', filter);
  const body = document.getElementById('price-rows');
  const info = tr => { const td = tr.insertCell(); td.innerHTML = '<button type="button" class="key-open row-info">详情</button>'; };
  rows.forEach(info);
  const form = document.getElementById('price-form');
  document.getElementById('new-price').onclick = () => document.getElementById('price-dialog').showModal();
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const tr = body.insertRow();
    tr.dataset.type = data.ptype;
    tr.dataset.audience = data.paudience;
    tr.innerHTML = '<td></td><td></td><td></td><td></td><td></td><td><span class="status-live">已发布</span></td>';
    tr.cells[0].textContent = data.cap;
    tr.cells[1].textContent = data.ptype === 'model' ? '模型' : '工具服务';
    tr.cells[2].textContent = data.paudience === 'internal' ? '内部' : '外部';
    tr.cells[3].textContent = Number(data.rate) === 0 ? '¥0.00 · 免费' : '¥' + data.rate + ' / ' + (data.cap.includes('次') ? '次' : '千 Token');
    tr.cells[4].textContent = data.event;
    tr.dataset.note = (data.start ? '生效日期 ' + data.start + '；' : '') + '示例价目，保存后仅在当前页面展示。';
    info(tr);
    rows.push(tr);
    document.getElementById('price-dialog').close();
    form.reset();
    filter();
  });
})();
(() => {
  const dialog = document.querySelector('#policy-editor');
  const form = dialog.querySelector('form');
  const items = policyStore.read();
  let current;
  const editable = () => by('demo-role').value === '财务';
  function open(item) {
    current = item;
    form.reset();
    for (const name of ['title','tier','start','end','priority','dimension','rate']) {
      if (item) form.elements[name].value = item[name];
    }
    if (!item) form.elements.priority.value = 1;
    form.querySelector('fieldset').disabled = !editable();
    form.querySelector('[type=submit]').hidden = !editable();
    dialog.showModal();
  }
  function render() {
    by('policies').replaceChildren();
    for (const item of items) {
      const row = by('policies').insertRow();
      for (const value of [item.title,item.tier,[item.start || '不限',item.end || '不限'].join(' 至 ')]) row.insertCell().textContent = value;
      const button = document.createElement('button');
      button.textContent = editable() ? '查看 / 编辑' : '详情';
      button.onclick = () => open(item);
      row.insertCell().append(button);
    }
  }
  by('new-policy').onclick = () => open(null);
  form.onsubmit = event => {
    event.preventDefault();
    if (!editable()) return;
    const data = Object.fromEntries(new FormData(form));
    if (data.start && data.end && data.start > data.end) return alert('结束日期不能早于开始日期');
    if (items.some(x => x !== current && x.dimension === data.dimension && +x.priority === +data.priority &&
      (x.tier === data.tier || [x.tier,data.tier].includes('全部')) && (!x.end || !data.start || x.end >= data.start) &&
      (!data.end || !x.start || data.end >= x.start))) return alert('该资源在相同客群和时段已有同优先级价格');
    if (current) Object.assign(current,data);
    else items.push({...data,id:crypto.randomUUID()});
    policyStore.write(items);
    render();
    dialog.close();
  };
  document.addEventListener('demo-role-changed', () => {dialog.close(); render();});
  render();
})();
