"use strict";
for (const form of document.querySelectorAll("[data-raid-signup]")) {
    const character=form.elements.character, spec=form.elements.spec;
    const hint=form.querySelector("[data-derived-role]");
    const preview=form.querySelector("[data-selected-spec-icon]");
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
        if(preview){
            const icon=spec.selectedOptions[0]?.dataset.icon;
            preview.hidden=!icon;
            if(icon)preview.src=icon;
            else preview.removeAttribute("src");
        }
        if (hint) hint.textContent=role?((document.documentElement.lang==="en"?"Role: ":"Rolle: ")+role):(document.documentElement.lang==="en"?"The role is automatically derived from the spec.":"Die Rolle ergibt sich automatisch aus dem Specc.");
    }
    character.addEventListener("change",()=>{spec.value="";update(true);});
    const saveSpec=form.querySelector("[data-save-spec]");
    spec.addEventListener("change",()=>{
        update(false);
        if(saveSpec && spec.value && character.value===saveSpec.dataset.character && spec.value!==form.elements.expected_spec.value){
            form.requestSubmit(saveSpec);
        }
    });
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

const countdowns=document.querySelectorAll("[data-countdown]");
function updateRaidCountdowns(){
    const fmt=new Intl.RelativeTimeFormat(document.documentElement.lang||"de",{numeric:"auto"});
    for(const node of countdowns){
        const seconds=Number(node.dataset.countdown)-Date.now()/1000;
        if(!Number.isFinite(seconds))continue;
        const abs=Math.abs(seconds);
        const unit=abs>=86400?"day":abs>=3600?"hour":"minute";
        const divisor=unit==="day"?86400:unit==="hour"?3600:60;
        node.textContent=fmt.format(Math.round(seconds/divisor),unit);
    }
}
if(countdowns.length){updateRaidCountdowns();setInterval(updateRaidCountdowns,30000);}
