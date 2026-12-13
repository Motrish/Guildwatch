/* Progressive enhancement: the existing POST form is authoritative.
   Every move also works via a native select (keyboard, touch, no JS). */
(() => {
  const form = document.querySelector('[data-raid-plan]');
  if (!form) return;
  const board = form.querySelector('[data-plan-board]');
  const cards = [...form.querySelectorAll('[data-plan-card]')];
  const zones = new Map([...form.querySelectorAll('[data-plan-drop]')].map(z => [z.dataset.planDrop,z]));
  const select = c => c.querySelector('[data-plan-position]');
  const old = new Map(cards.map(c => [c,select(c).value]));
  let dragging = null;
  const announcement = form.querySelector('[data-plan-announcement]');
  function render() {
    for (const card of cards) {
      const target = zones.get(select(card).value) || zones.get('');
      if (card.parentElement !== target.querySelector('[data-plan-content]')) target.querySelector('[data-plan-content]').append(card);
      const spec = card.querySelector('[data-plan-spec]').selectedOptions[0];
      const role = card.querySelector('[data-plan-role]');
      role.dataset.planRole = spec.dataset.role;
      role.textContent = spec.dataset.label;
    }
  }
  function move(card, dest) {
    if (!zones.has(dest) || ![...select(card).options].some(o => o.value === dest)) return;
    const previous = old.get(card);
    const other = dest !== '' && dest !== '0' && cards.find(c => c !== card && select(c).value === dest);
    if (other) {
      const swap = zones.has(previous) ? previous : '';
      select(other).value = swap;
      old.set(other,swap);
    }
    select(card).value = dest;
    old.set(card,dest);
    render();
    announcement.textContent = select(card).selectedOptions[0].textContent;
  }
  board.hidden = false;
  for (const card of cards) {
    const handle = card.querySelector('[data-plan-drag]');
    handle.draggable = true;
    select(card).addEventListener('change', () => move(card,select(card).value));
    card.querySelector('[data-plan-spec]').addEventListener('change', render);
    handle.addEventListener('dragstart', e => {
      dragging = card;
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain',card.dataset.planCard);
      card.classList.add('raid-plan-dragging');
    });
    handle.addEventListener('dragend', () => {
      dragging = null;
      card.classList.remove('raid-plan-dragging');
      for (const zone of zones.values()) zone.classList.remove('raid-plan-over');
    });
  }
  for (const [dest,zone] of zones) {
    zone.addEventListener('dragover', e => {
      if (!dragging) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
      zone.classList.add('raid-plan-over');
    });
    zone.addEventListener('dragleave', e => {
      if (!(e.relatedTarget instanceof Node) || !zone.contains(e.relatedTarget)) zone.classList.remove('raid-plan-over');
    });
    zone.addEventListener('drop', e => {
      if (!dragging) return;
      e.preventDefault();
      zone.classList.remove('raid-plan-over');
      move(dragging,dest);
    });
  }
  render();
})();
