"use strict";
// Only same-origin cached history; no provider credentials or write requests.
document.querySelectorAll("[data-ah-chart]").forEach(root => {
    const category = root.querySelector("[data-ah-category]");
    const item = root.querySelector("[data-ah-item]");
    const period = root.querySelector("[data-ah-period]");
    const canvas = root.querySelector("canvas");
    const status = root.querySelector("[data-ah-status]");
    if (!item || !canvas || !period) return;
    let points = [], sequence = 0, pending;
    let eventTimes=[];
    try {eventTimes=JSON.parse(root.dataset.events||"[]").map(Date.parse).filter(Number.isFinite);} catch {}
    const number = new Intl.NumberFormat(root.dataset.locale === "en" ? "en-GB" : "de-DE", {maximumFractionDigits:2});
    const date = new Intl.DateTimeFormat(root.dataset.locale === "en" ? "en-GB" : "de-DE", {month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",timeZone:"UTC"});
    function draw() {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const w = Math.max(1, canvas.clientWidth), h = Math.max(1, canvas.clientHeight);
        canvas.width = Math.round(w*dpr); canvas.height = Math.round(h*dpr);
        const c = canvas.getContext("2d"); if (!c) return;
        c.scale(dpr,dpr);
        const values = points.flatMap(p => [p.market,p.minimum]).filter(v => Number.isFinite(v));
        if (!values.length) return;
        const max = Math.max(...values)/10000, min = Math.min(...values)/10000;
        const top = max === min ? max + Math.max(.01,max*.01) : max;
        const bottom = max === min ? Math.max(0,min-Math.max(.01,min*.01)) : min;
        const times = points.map(p => Date.parse(p.at));
        const first = times[0], last = times[times.length-1];
        const left=65, right=w-12, up=12, down=h-25;
        if (right <= left || down <= up) return;
        const x = t => first === last ? (left+right)/2 : left+(t-first)/(last-first)*(right-left);
        const y = v => down-(v/10000-bottom)/(top-bottom)*(down-up);
        c.font="11px system-ui"; c.fillStyle=getComputedStyle(root).color;
        for(let i=0;i<=4;i++) {
            const v=bottom+(top-bottom)*i/4, yy=down-(down-up)*i/4;
            c.fillText(number.format(v)+"g",2,yy+4);
            c.globalAlpha=.18; c.strokeStyle=c.fillStyle; c.beginPath(); c.moveTo(left,yy); c.lineTo(right,yy); c.stroke(); c.globalAlpha=1;
        }
        c.fillText(date.format(first),left, h-5);
        if(first!==last){const label=date.format(last); c.fillText(label,Math.max(left,right-c.measureText(label).width),h-5);}
        c.setLineDash([4,4]); c.strokeStyle=getComputedStyle(root).color; c.globalAlpha=.6;
        for(const t of eventTimes){
            if(t<first||t>last)continue;
            c.beginPath();c.moveTo(x(t),up);c.lineTo(x(t),down);c.stroke();
        }
        c.setLineDash([]);c.globalAlpha=1;
        const gap = (Number(period.value)<=7?15:Number(period.value)<=90?60:1440)*60000*1.5;
        [["market","#d6ad61"],["minimum","#62b7d7"]].forEach(([key,color])=>{
            c.strokeStyle=color; c.fillStyle=color; c.lineWidth=1.8;
            let previous=null;
            points.forEach((p,i)=>{
                const value=p[key], t=times[i];
                if(!Number.isFinite(value)){previous=null;return;}
                const xx=x(t), yy=y(value);
                if(previous && t-previous.t<=gap){c.beginPath();c.moveTo(previous.x,previous.y);c.lineTo(xx,yy);c.stroke();}
                c.beginPath();c.arc(xx,yy,1.8,0,Math.PI*2);c.fill();
                previous={t,x:xx,y:yy};
            });
        });
    }
    function syncCategory() {
        if (!category) return;
        Array.from(item.options).forEach(o => {o.hidden=Boolean(category.value && o.dataset.category!==category.value);o.disabled=o.hidden;});
        if(item.selectedOptions[0]?.disabled) item.value=Array.from(item.options).find(o=>!o.disabled)?.value || "";
    }
    async function load() {
        const n=++sequence;
        pending?.abort();
        pending=new AbortController();
        const option=item.selectedOptions[0];
        root.querySelectorAll("[data-ah-detail]").forEach(d=>d.hidden=d.dataset.ahDetail!==item.value);
        points=[]; draw();
        if(!option){status.textContent=root.dataset.empty;return;}
        status.textContent=root.dataset.loading;
        try {
            const url=new URL(option.dataset.url,location.origin);
            if(url.origin!==location.origin) throw new Error("origin");
            url.searchParams.set("days",period.value);
            const r=await fetch(url,{credentials:"same-origin",cache:"no-store",signal:pending.signal});
            if(!r.ok) throw new Error("status");
            const data=await r.json();
            if(n!==sequence)return;
            points=data.points.filter(p=>Number.isFinite(Date.parse(p.at)));
            draw();
            const valid=points.filter(p=>Number.isFinite(p.market)||Number.isFinite(p.minimum));
            status.textContent=valid.length?valid.length+" · UTC · "+root.dataset.marketLabel+": "+(Number.isFinite(valid[valid.length-1].market)?number.format(valid[valid.length-1].market/10000)+"g":"—"):root.dataset.empty;
        }catch(e){if(n===sequence&&e.name!=="AbortError")status.textContent=root.dataset.error;}
    }
    category?.addEventListener("change",()=>{syncCategory();load();});
    item.addEventListener("change",load); period.addEventListener("change",load);
    if(window.ResizeObserver)new ResizeObserver(draw).observe(canvas);
    else window.addEventListener("resize",draw);
    syncCategory();load();
});

// Reorder complete row groups so expanded recipe details stay attached.
// These controls never call the API or modify persisted market data.
document.querySelectorAll("[data-ah-market]").forEach(root => {
    const table = root.querySelector(".ah-compact-table");
    if (!table) return;
    const collator = new Intl.Collator(document.documentElement.lang || "de", {numeric:true, sensitivity:"base"});
    const groups = [...table.querySelectorAll("[data-ah-market-row]")];
    const headers = [...table.querySelectorAll("[data-ah-sort]")];
    headers.forEach(button => {
        button.disabled = false;
        button.addEventListener("click", () => {
            const heading = button.closest("th");
            const ascending = heading.getAttribute("aria-sort") !== "ascending";
            const key = button.dataset.ahSort;
            const number = button.dataset.kind === "number";
            groups.sort((a,b) => {
                const av = a.dataset[key], bv = b.dataset[key];
                // Unknown data always sorts after real observations, including zero.
                if (av === "" || bv === "") return av === bv ? 0 : av === "" ? 1 : -1;
                const cmp = number ? Number(av)-Number(bv) : collator.compare(av,bv);
                return (ascending ? cmp : -cmp) || collator.compare(a.dataset.name,b.dataset.name);
            });
            groups.forEach(group => table.append(group));
            headers.forEach(other => {
                other.closest("th").setAttribute("aria-sort", other === button ? ascending ? "ascending" : "descending" : "none");
                other.querySelector("span").textContent = other === button ? ascending ? "↑" : "↓" : "↕";
            });
        });
    });
    table.querySelectorAll("[data-ah-expand]").forEach(button => {
        const group = button.closest("tbody");
        const detail = group.querySelector(".ah-recipe-row");
        if (!detail || detail.id !== button.getAttribute("aria-controls")) return;
        button.hidden = false;
        button.addEventListener("click", () => {
            const expanded = button.getAttribute("aria-expanded") !== "true";
            button.setAttribute("aria-expanded",String(expanded));
            group.dataset.expanded = String(expanded);
            detail.hidden = !expanded;
        });
    });
});
