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
})();
