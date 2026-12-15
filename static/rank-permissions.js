"use strict";
for (const form of document.querySelectorAll("[data-rank-matrix]")) {
 const cells = Array.from(form.querySelectorAll("[data-cell-group]"));
 const bulk = Array.from(form.querySelectorAll("[data-group-all], [data-group-rank]"));
 const initial = new Map(cells.map(cell => [cell, cell.value]));
 const status = form.querySelector("[data-matrix-status]");
 const reset = form.querySelector("[data-matrix-reset]");
 const save = form.querySelector("[data-matrix-save]");
 const activating = form.querySelector('[name="revision"]').value === "0";
 const confirm = form.querySelector('[name="confirm_migration"]');
 const targets = control => cells.filter(cell => cell.dataset.cellGroup === (control.dataset.groupAll || control.dataset.groupRank) && (!control.dataset.rank || cell.dataset.rank === control.dataset.rank));
 const sync = () => {
  let changed = 0;
  for (const cell of cells) {
   const dirty = cell.value !== initial.get(cell);
   cell.dataset.level = cell.value;
   cell.classList.toggle("rank-cell-changed", dirty);
   if (dirty) changed++;
  }
  for (const control of bulk) {
   const values = targets(control).map(cell => cell.value);
   control.value = values.length && values.every(v => v === values[0]) ? values[0] : "";
   control.dataset.level = control.value;
  }
  status.textContent = changed ? status.dataset.dirty + " " + changed : status.dataset.clean;
  status.dataset.count = String(changed);
  reset.hidden = !changed;
  save.disabled = form.dataset.activationLocked === '1' || (activating ? !confirm.checked : !changed);
 };
 form.addEventListener("change", event => {
  if (bulk.includes(event.target) && event.target.value !== "") for (const cell of targets(event.target)) cell.value = event.target.value;
  sync();
 });
 reset.addEventListener("click", () => { for (const cell of cells) cell.value = initial.get(cell); sync(); });
 form.addEventListener("submit", () => { save.disabled = true; });
 window.addEventListener("pageshow", sync);
 sync();
}
