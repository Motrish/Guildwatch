"use strict";
for (const form of document.querySelectorAll("[data-raid-signup]")) {
    const character=form.elements.character, role=form.elements.role, spec=form.elements.spec;
    if (!character || !role || !spec) continue;
    function filter() {
        const token=character.selectedOptions[0]?.dataset.class;
        for (const option of spec.options) {
            if (!option.value) continue;
            const valid=option.dataset.class===token && option.dataset.roles.includes(role.value);
            option.hidden=!valid; option.disabled=!valid;
        }
        if (spec.selectedOptions[0]?.disabled) spec.value="";
    }
    character.addEventListener("change",filter);
    role.addEventListener("change",filter);
    filter();
}
