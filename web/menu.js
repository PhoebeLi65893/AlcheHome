// The menu button at the top left. The menu bar (.tabs) stays hidden until it is pressed, and closes
// after a choice, a click anywhere else, or Escape. Styles: "navigation" in theme.css.
(() => {
  'use strict';
  document.addEventListener('DOMContentLoaded', () => {
    const bar = document.querySelector('.tabs');
    if (!bar) return;
    bar.id = bar.id || 'menuBar';
    const btn = document.createElement('button');
    btn.id = 'menuBtn';
    btn.type = 'button';
    btn.setAttribute('aria-controls', bar.id);

    const isOpen = () => document.body.classList.contains('menu-open');
    const setOpen = open => {
      document.body.classList.toggle('menu-open', open);
      btn.setAttribute('aria-expanded', String(open));
    };
    const label = () => {
      btn.title = _('Menu');
      btn.setAttribute('aria-label', _('Menu'));
    };

    btn.onclick = () => setOpen(!isOpen());
    bar.addEventListener('click', e => { if (e.target.closest('.tab')) setOpen(false); });
    document.addEventListener('click', e => {
      if (isOpen() && !bar.contains(e.target) && !btn.contains(e.target)) setOpen(false);
    });
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && isOpen()) { setOpen(false); btn.focus(); }
    });

    bar.before(btn);            // next to the bar, so it is only there while someone is signed in
    setOpen(false);
    label();
    I18N.onChange(label);
  });
})();
