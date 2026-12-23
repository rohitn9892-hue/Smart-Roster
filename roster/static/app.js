// Edit windows: load the form for a clicked day
const dialog = document.getElementById('dialog');
document.addEventListener('click', async (e) => {
  const cell = e.target.closest('[data-dialog]');
  if (cell) {
    const url = cell.dataset.dialog + '&next=' + encodeURIComponent(location.pathname + location.search);
    const res = await fetch(url);
    dialog.querySelector('div').innerHTML = res.ok ? await res.text() : '<p>Could not load this day. Refresh the page.</p>';
    dialog.showModal();
  } else if (e.target === dialog || e.target.closest('.close')) {
    dialog.close();
  }
});

// Ask before big actions, and show progress while the scheduler runs
document.addEventListener('submit', (e) => {
  const f = e.target;
  if (f.dataset.confirm && !confirm(f.dataset.confirm)) return e.preventDefault();
  sessionStorage.setItem('scroll', JSON.stringify([location.pathname, scrollY, document.querySelector('.gridwrap')?.scrollLeft || 0]));
  if ('busy' in f.dataset) document.getElementById('busy').hidden = false;
});
addEventListener('pageshow', () => { document.getElementById('busy').hidden = true; });

// Return to the same place after an edit
const saved = JSON.parse(sessionStorage.getItem('scroll') || 'null');
sessionStorage.removeItem('scroll');
if (saved && saved[0] === location.pathname && !location.hash && !document.querySelector('.flash.bad')) {
  scrollTo(0, saved[1]);
  const g = document.querySelector('.gridwrap');
  if (g) g.scrollLeft = saved[2];
}

document.getElementById('filter')?.addEventListener('input', (e) => {
  const q = e.target.value.trim().toLowerCase();
  document.querySelectorAll('.grid tr[data-name]').forEach((r) => { r.hidden = !r.dataset.name.includes(q); });
});
