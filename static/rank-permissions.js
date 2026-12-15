"use strict";
for (const form of document.querySelectorAll("[data-rank-matrix]")) {
 const cells = Array.from(form.querySelectorAll("[data-cell-group]"));
 const bulk = Array.from(form.querySelectorAll("[data-group-all], [data-group-rank]"));
 const targets = control => cells.filter(cell => cell.dataset.cellGroup === (control.dataset.groupAll || control.dataset.groupRank) && (!control.dataset.rank || cell.dataset.rank === control.dataset.rank));
 const sync = () => { for (const control of bulk) { const values = targets(control).map(cell => cell.value); control.value = values.every(v => v === values[0]) ? values[0] : ""; } };
 form.addEventListener("change", event => { if (bulk.includes(event.target) && event.target.value !== "") for (const cell of targets(event.target)) cell.value = event.target.value; sync(); });
 sync();
}
