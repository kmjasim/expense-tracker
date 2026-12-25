(() => {
  const find = document.querySelector('#findPage');
  if (!find) return;
  const rail = document.querySelector('#railSwitch');
  function compact(enabled) {
    document.body.classList.toggle('narrow-rail', enabled);
    rail.setAttribute('aria-pressed', String(enabled));
    rail.title = enabled ? 'Expand navigation' : 'Compact navigation';
  }
  try { compact(localStorage.getItem('et.compact') === 'yes'); } catch {}
  rail.addEventListener('click', () => {
    const enabled = !document.body.classList.contains('narrow-rail');
    compact(enabled);
    try { localStorage.setItem('et.compact', enabled ? 'yes' : 'no'); } catch {}
  });
  const active = document.querySelector('.et-nav [aria-current]');
  if (active && active.getBoundingClientRect().bottom > active.closest('nav').getBoundingClientRect().bottom)
    active.scrollIntoView({block:'nearest'});
  const search = find.querySelector('input');
  const links = [...find.querySelectorAll('a')];
  function filter() {
    const query = search.value.toLowerCase().trim();
    links.forEach(link => link.hidden = !link.textContent.toLowerCase().includes(query));
    find.querySelector('p').hidden = links.some(link => !link.hidden);
  }
  search.addEventListener('input', filter);
  search.addEventListener('keydown', event => {
    if (event.key === 'Enter') links.find(link => !link.hidden)?.click();
  });
  for (const button of document.querySelectorAll('[data-open]')) {
    button.addEventListener('click', () => {
      const sheet = document.getElementById(button.dataset.open);
      if (sheet === find) {
        search.value = '';
        filter();
      }
      sheet.showModal();
      sheet.scrollTop = 0;
    });
  }
  for (const sheet of document.querySelectorAll('dialog.sheet')) {
    sheet.querySelector('[data-close]').onclick = () => sheet.close();
    sheet.addEventListener('click', event => {
      if (event.target.closest('a')) sheet.close();
      if (event.target !== sheet) return;
      const r = sheet.getBoundingClientRect();
      if (event.clientY < r.top || event.clientX < r.left || event.clientX > r.right || event.clientY > r.bottom) sheet.close();
    });
  }
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && !document.querySelector('dialog[open],.modal.show,.offcanvas.show')) {
      e.preventDefault();
      document.querySelector('[data-open="findPage"]').click();
    }
  });
  const field = document.querySelector('#paymentForm select[name=type]');
  const kind = new URLSearchParams(location.search).get('entry');
  if (field && ['expense','income'].includes(kind)) {
    field.value = kind;
    field.dispatchEvent(new Event('change', {bubbles:true}));
  }
  const mask = document.querySelector('#maskNet');
  if (mask) mask.onclick = () => {
    const value = document.querySelector('#netValue');
    value.hidden = !value.hidden;
    mask.setAttribute('aria-pressed', String(value.hidden));
    mask.firstElementChild.className = value.hidden ? 'bi bi-eye-slash' : 'bi bi-eye';
  };
})();
