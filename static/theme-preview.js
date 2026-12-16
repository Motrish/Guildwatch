"use strict";
for (const editor of document.querySelectorAll("[data-theme-preview]")) {
    const form = editor.closest("form");
    const theme = form.querySelector("[data-theme-select]");
    const toggle = editor.querySelector('[name="use_accent"]');
    const accent = editor.querySelector('[name="accent"]');
    const feedback = editor.querySelector("[data-theme-feedback]");
    const palettes = JSON.parse(editor.dataset.palettes);
    const surfaces = JSON.parse(editor.dataset.surfaces);
    const root = document.documentElement;
    const luminance = color => {
        const channels = [1,3,5].map(i=>parseInt(color.slice(i,i+2),16)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
        return channels[0]*.2126+channels[1]*.7152+channels[2]*.0722;
    };
    const contrast = (a,b) => {const x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);};
    const update = () => {
        const colors = {...palettes[theme.value]};
        const value = accent.value;
        const valid = !toggle.checked || (/^#[0-9a-f]{6}$/i.test(value)&&surfaces.every(key=>contrast(value,colors[key])>=4.5));
        accent.setCustomValidity(valid?"":feedback.dataset.invalid);
        feedback.textContent = toggle.checked ? (valid?feedback.dataset.valid:feedback.dataset.invalid) : "";
        if (toggle.checked && valid) {
            const ink=contrast(value,"#111111")>=contrast(value,"#ffffff")?"#111111":"#ffffff";
            Object.assign(colors,{gold:value,"accent-start":value,"accent-end":value,"accent-border":value,"accent-ink":contrast(value,ink)>=4.5?ink:"#000000"});
        }
        root.dataset.theme=theme.value;
        const themeColor=document.querySelector('meta[name="theme-color"]');
        if(themeColor)themeColor.content=colors.topbar;
        for (const [key,value] of Object.entries(colors)) root.style.setProperty("--"+key,value);
    };
    theme.addEventListener("change",()=>{if(!toggle.checked)accent.value=palettes[theme.value].gold;update();});
    toggle.addEventListener("change",update);
    accent.addEventListener("input",()=>{toggle.checked=true;update();});
    editor.querySelector("[data-theme-reset]").addEventListener("click",()=>{toggle.checked=false;accent.value=palettes[theme.value].gold;update();});
    update();
}
