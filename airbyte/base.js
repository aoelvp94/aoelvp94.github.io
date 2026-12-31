// Shared helpers: isometric tiles for the hero drawing, tab lists, copy buttons.
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);

// An isometric slab centred on x,y. s = half width, h = thickness.
function slab(x, y, s, h, top, left, right) {
  const k = s * 0.56;
  return `<path d="M${x} ${y + k + h + 14}l${s} ${-k} ${-s} ${-k} ${-s} ${k}z" fill="#000" opacity=".16"/>
  <path d="M${x - s} ${y}v${h}l${s} ${k}v${-h}z" fill="${left}"/>
  <path d="M${x + s} ${y}v${h}l${-s} ${k}v${-h}z" fill="${right}"/>
  <path d="M${x} ${y - k}l${s} ${k} ${-s} ${k} ${-s} ${-k}z" fill="${top}"/>
  <path d="M${x - s} ${y}l${s} ${k} ${s} ${-k}" fill="none" stroke="#fff" stroke-opacity=".7" stroke-width="1.5"/>`;
}
// Flat artwork laid on top of a slab.
const lay = (x, y, art) => `<g transform="translate(${x} ${y}) matrix(.866 .485 -.866 .485 0 0)">${art}</g>`;
const tag = (x, y, t, w = t.length * 9.6 + 22) =>
  `<g><rect x="${x - w / 2}" y="${y - 16}" width="${w}" height="30" rx="8" fill="#fff"/><text x="${x}" y="${y + 5}" text-anchor="middle" font-size="17" font-weight="600" fill="#12161f">${t}</text></g>`;

function tabs(el, items, pick, first = 0) {
  el.setAttribute('role', 'tablist');
  el.innerHTML = items.map((t, i) => `<button role="tab" id="${el.id}-${i}" type="button">${t}</button>`).join('');
  const all = [...el.children];
  const go = i => {
    all.forEach((b, n) => { b.setAttribute('aria-selected', n === i); b.tabIndex = n === i ? 0 : -1; });
    pick(i);
  };
  all.forEach((b, i) => {
    b.onclick = () => go(i);
    b.onkeydown = e => {
      const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (d) { const n = (i + d + all.length) % all.length; all[n].focus(); go(n); }
    };
  });
  go(first);
}
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-copy]');
  if (!b) return;
  try { await navigator.clipboard.writeText($(b.dataset.copy).textContent); b.textContent = 'Copied'; }
  catch { b.textContent = 'Select the text to copy'; }
  setTimeout(() => { b.textContent = 'Copy'; }, 1600);
});
