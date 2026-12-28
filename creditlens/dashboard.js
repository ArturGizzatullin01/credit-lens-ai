const menu = document.querySelector('#menu');
function toggleMenu(open) {
  document.body.classList.toggle('expanded', open);
  menu?.setAttribute('aria-expanded', String(open));
}
if (menu) menu.onclick = () => toggleMenu(!document.body.classList.contains('expanded'));
document.addEventListener('keydown', e => { if (e.key === 'Escape') toggleMenu(false); });
document.addEventListener('click', e => {
  const button = e.target.closest('[data-dialog]');
  if (button) document.getElementById(button.dataset.dialog).showModal();
  if (e.target.closest('[data-close]')) e.target.closest('dialog').close();
  if (!e.target.closest('aside, #menu') || e.target.closest('nav a, .tools')) toggleMenu(false);
});
const links = [...document.querySelectorAll('nav a')];
function highlight() {
  const active = links.find(a => a.hash && a.hash === location.hash) || links[0];
  links.forEach(a => a === active ? a.setAttribute('aria-current','location') : a.removeAttribute('aria-current'));
}
window.addEventListener('hashchange', highlight);
highlight();
document.querySelectorAll('form').forEach(form => form.addEventListener('submit', () => {
  const button = form.querySelector('button');
  button.disabled = true;
  button.textContent = 'Проверяем…';
}));
window.addEventListener('pageshow', event => {
  if (event.persisted) document.querySelectorAll('form button').forEach(button => {
    button.disabled = false;
    button.textContent = button.closest('#custom') ? 'Проверить компанию' :
      button.closest('.example-editor') ? 'Сверить копию' : 'Открыть пример';
  });
});
const file = document.getElementById('file');
file?.addEventListener('change', () => {
  document.getElementById('filename').textContent = file.files[0]?.name || 'Выберите файл';
});

document.querySelector('#print-memo')?.addEventListener('click', () => window.print());

const extraction = document.querySelector('#custom-mode');
if (extraction) {
  function showModelNotice() {
    document.querySelector('#model-note').hidden = extraction.value === 'deterministic';
  }
  extraction.addEventListener('change', showModelNotice);
  window.addEventListener('pageshow', showModelNotice);
  showModelNotice();
}

document.querySelector('#workflow a')?.addEventListener('click', () => {
  document.getElementById('diagnostics').open = true;
});
