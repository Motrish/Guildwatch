"use strict";
for (const list of document.querySelectorAll("[data-dashboard-order]")) {
    let dragged = null;
    const items = () => [...list.querySelectorAll("[data-widget-id]")];
    const refresh = (item) => {
        const rows = items();
        for (const [i, row] of rows.entries()) {
            row.querySelector('[data-widget-move="up"]').setAttribute("aria-disabled", String(i === 0));
            row.querySelector('[data-widget-move="down"]').setAttribute("aria-disabled", String(i === rows.length - 1));
        }
        if (item) {
            const status = list.parentElement.querySelector("[data-widget-status]");
            status.textContent = item.querySelector("label").textContent.trim() + " · " + (rows.indexOf(item) + 1) + "/" + rows.length;
        }
    };
    list.addEventListener("click", event => {
        const button = event.target.closest("[data-widget-move]");
        if (!button || button.getAttribute("aria-disabled") === "true") return;
        const row = button.closest("[data-widget-id]");
        if (button.dataset.widgetMove === "up" && row.previousElementSibling) list.insertBefore(row, row.previousElementSibling);
        else if (button.dataset.widgetMove === "down" && row.nextElementSibling) list.insertBefore(row.nextElementSibling, row);
        refresh(row);
        button.focus();
    });
    list.addEventListener("dragstart", event => {
        dragged = event.target.closest("[data-widget-id]");
        if (!dragged) return;
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", dragged.dataset.widgetId);
    });
    list.addEventListener("dragover", event => { if (dragged) event.preventDefault(); });
    list.addEventListener("drop", event => {
        if (!dragged) return;
        event.preventDefault();
        const target = event.target.closest("[data-widget-id]");
        if (target && target !== dragged) {
            const rect = target.getBoundingClientRect();
            list.insertBefore(dragged, event.clientY < rect.top + rect.height / 2 ? target : target.nextElementSibling);
            refresh(dragged);
        }
        dragged = null;
    });
    list.addEventListener("dragend", () => { dragged = null; });
    refresh();
}
