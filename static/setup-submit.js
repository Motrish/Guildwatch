"use strict";
(() => {
    const form = document.getElementById("setup-form");
    if (!form) return;
    const message = document.getElementById("setup-validation");
    const progress = document.getElementById("setup-progress");
    // Native constraint validation prevents submit before the submit event.
    // Show a persistent explanation beside the action, never echo input values.
    let firstInvalid = null;
    form.addEventListener("invalid", event => {
        if (firstInvalid) return;
        firstInvalid = event.target;
        const field = event.target;
        const label = field.labels && field.labels[0];
        const title = label ? Array.from(label.childNodes)
            .filter(node => node.nodeType === Node.TEXT_NODE)
            .map(node => node.textContent.trim()).filter(Boolean).join(" ") : "";
        message.textContent = message.dataset.message + " " + (title || field.name) + ". " + field.validationMessage;
        message.hidden = false;
        progress.hidden = true;
        queueMicrotask(() => { firstInvalid = null; });
    }, true);
    form.addEventListener("input", () => { message.hidden = true; });
    form.addEventListener("change", () => { message.hidden = true; });
    form.addEventListener("submit", () => {
        message.hidden = true;
        progress.hidden = false;
    });
    window.addEventListener("pageshow", () => { progress.hidden = true; });
})();
