(() => {
  const root = document.querySelector('#attendance');
  const grid = root.querySelector('#wc-grid');
  const dialog = root.querySelector('dialog');
  const form = dialog.querySelector('form');
  const fields = form.elements;
  const copy = dialog.querySelector('.wc-copy');
  const days = [...grid.querySelectorAll('.wc-day')];
  let previous;
  function setMode() {
    const leave = fields.leave_type.value !== 'work';
    fields.is_full_day_leave.disabled = !leave;
    const shift = form.querySelector('fieldset');
    shift.hidden = shift.disabled = leave;
  }
  function fillShift(day) {
    fields.in_time.value = day.dataset.start;
    fields.out_time.value = day.dataset.end;
    fields.lunch_minutes.value = day.dataset.lunch;
  }
  fields.leave_type.onchange = setMode;
  copy.onclick = () => fillShift(previous);
  dialog.querySelector('.wc-close').onclick = () => dialog.close();
  days.forEach((day, i) => day.onclick = () => {
    const data = day.dataset;
    fields.work_date.value = data.date;
    fields.note.value = data.note;
    fields.leave_type.value = day.classList.contains('paid') ? 'paid'
      : day.classList.contains('unpaid') ? 'unpaid' : 'work';
    fillShift(day);
    setMode();
    previous = days.slice(0, i).reverse().find(d =>
      d.matches('.work,.extra') && d.dataset.start && d.dataset.end);
    copy.hidden = !previous;
    dialog.querySelector('h3').textContent = new Date(data.date+'T12:00').toLocaleDateString(
      'en-US', {weekday:'long', month:'short', day:'numeric'});
    dialog.querySelector('p').textContent = data.status;
    dialog.showModal();
  });
  const tabs = root.querySelectorAll('[data-view]');
  tabs.forEach(tab => tab.onclick = () => {
    grid.hidden = tab.dataset.view === 'list';
    root.querySelector('#wc-list').hidden = !grid.hidden;
    tabs.forEach(t => t.setAttribute('aria-pressed', t === tab));
  });
  let start;
  grid.addEventListener('touchstart', e => {
    start = e.touches.length === 1 ? e.touches[0] : null;
  }, {passive:true});
  grid.addEventListener('touchend', e => {
    if (!start) return;
    const dx = e.changedTouches[0].clientX - start.clientX;
    const dy = e.changedTouches[0].clientY - start.clientY;
    if (Math.abs(dx)>80 && Math.abs(dx)>Math.abs(dy)*2)
      root.querySelectorAll('nav a')[dx<0 ? 2 : 0].click();
    start = null;
  });
})();
