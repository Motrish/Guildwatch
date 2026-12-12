(() => {
  "use strict";
  for(const radio of document.querySelectorAll("[data-main-radio]")){
    radio.addEventListener("change",()=>{if(radio.checked && radio.form)radio.form.requestSubmit();});
  }
  for(const button of document.querySelectorAll("[data-main-save]"))button.hidden=true;
  const panel=document.querySelector("[data-member-panel]");
  if(!panel)return;
  const controls=panel.querySelector("[data-member-controls]");
  const filters=Object.fromEntries([...panel.querySelectorAll("[data-member-filter]")].map(e=>[e.dataset.memberFilter,e]));
  const groups=[...panel.querySelectorAll("[data-member-group]")].map(body=>({body,main:body.querySelector(".main-row"),twinks:[...body.querySelectorAll(".twink-row")],toggle:body.querySelector("[data-twink-toggle]"),open:false}));
  let wasFiltering=false;
  const fold=s=>s.toLocaleLowerCase("de");
  function refresh(autoOpen=false){
    const query=fold(filters.name.value.trim()),cls=filters.class.value,role=filters.role.value,level=Number(filters.level.value)||0;
    const filtering=Boolean(query||cls||role||level);
    const matches=row=>{
      const d=row.dataset;
      return (!query||fold(d.name).includes(query))&&(!cls||(cls==="unknown"?!d.class:d.class===cls))&&(!role||(role==="unknown"?!d.role:d.role.includes(role)))&&(!level||Number(d.level)>=level);
    };
    let count=0,total=0;
    for(const g of groups){
      const mainMatch=matches(g.main),twinkMatches=g.twinks.map(matches),found=twinkMatches.filter(Boolean).length;
      total+=1+g.twinks.length;count+=Number(mainMatch)+found;
      g.body.hidden=!mainMatch&&!found;
      g.main.classList.toggle("member-context",!mainMatch&&found>0);
      if(autoOpen&&filtering)g.open=found>0;
      if(wasFiltering&&!filtering)g.open=false;
      for(let i=0;i<g.twinks.length;i++)g.twinks[i].hidden=!g.open||!twinkMatches[i];
      if(g.toggle){
        g.toggle.setAttribute("aria-expanded",String(g.open));
        g.toggle.querySelector("span").textContent=g.open?"▾":"▸";
        g.toggle.querySelector("small").textContent=String(found);
        g.toggle.disabled=found===0;
      }
    }
    wasFiltering=filtering;
    panel.querySelector("[data-member-count]").textContent=count+" / "+total+" Charaktere";
    panel.querySelector("[data-member-empty]").hidden=count!==0;
  }
  for(const g of groups)if(g.toggle)g.toggle.addEventListener("click",()=>{g.open=!g.open;refresh();});
  for(const input of Object.values(filters))input.addEventListener("input",()=>refresh(true));
  panel.querySelector("[data-expand-all]").addEventListener("click",()=>{for(const g of groups)g.open=true;refresh();});
  panel.querySelector("[data-collapse-all]").addEventListener("click",()=>{for(const g of groups)g.open=false;refresh();});
  panel.querySelector("[data-member-reset]").addEventListener("click",()=>{for(const input of Object.values(filters))input.value="";for(const g of groups)g.open=false;refresh();});
  controls.hidden=false;refresh();
})();
