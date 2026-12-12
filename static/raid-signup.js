"use strict";
for (const form of document.querySelectorAll("[data-raid-signup]")) {
    const character=form.elements.character, spec=form.elements.spec;
    const hint=form.querySelector("[data-derived-role]");
    if (!character || !spec) continue;
    function update(useDefault=false) {
        const token=character.selectedOptions[0]?.dataset.class;
        for (const option of spec.options) {
            if (!option.value) continue;
            const valid=option.dataset.class===token;
            option.hidden=!valid; option.disabled=!valid;
        }
        if (spec.selectedOptions[0]?.disabled) spec.value="";
        if(useDefault||!spec.value){const preferred=character.selectedOptions[0]?.dataset.mainSpec; if(preferred&&Array.from(spec.options).some(o=>o.value===preferred&&!o.disabled))spec.value=preferred;}
        const role=spec.selectedOptions[0]?.dataset.role;
        if (hint) hint.textContent=role?"Rolle: "+role:"Die Rolle ergibt sich automatisch aus dem Specc.";
    }
    character.addEventListener("change",()=>{spec.value="";update(true);});
    spec.addEventListener("change",()=>{const role=spec.selectedOptions[0]?.dataset.role;if(hint)hint.textContent=role?"Rolle: "+role:"Die Rolle ergibt sich automatisch aus dem Specc.";});
    update();
    form.addEventListener("submit",event=>{
        if (["6","9"].includes(event.submitter?.value) && !spec.value) {
            event.preventDefault();
            spec.setCustomValidity("Bitte einen Specc auswählen.");
            spec.reportValidity();
            spec.setCustomValidity("");
        }
    });
}
