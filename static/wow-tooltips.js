(() => {
  "use strict";
  const selector="[data-wow-item],[data-wow-character],[data-wow-spell],[data-wow-quest],[data-wow-talent]";
  const tip=document.createElement("div");
  tip.className="wow-tooltip";tip.id="guildsync-wow-tooltip";tip.setAttribute("role","tooltip");tip.hidden=true;
  document.body.append(tip);
  const cache=new Map(), pending=new Map();
  const CACHE_LIMIT=128, CACHE_TTL=5*60*1000, PENDING_LIMIT=8;
  function cached(key){
    const entry=cache.get(key);
    if(!entry)return undefined;
    cache.delete(key);
    if(entry.expires<=Date.now())return undefined;
    cache.set(key,entry);
    return entry.data;
  }
  function remember(key,data){
    cache.delete(key);
    cache.set(key,{data,expires:Date.now()+CACHE_TTL});
    while(cache.size>CACHE_LIMIT)cache.delete(cache.keys().next().value);
  }
  function request(key,url){
    const hit=cached(key);
    if(hit)return Promise.resolve(hit);
    if(pending.has(key))return pending.get(key);
    if(pending.size>=PENDING_LIMIT)return Promise.resolve(null);
    const task=fetch(url,{credentials:"same-origin",headers:{Accept:"application/json"}})
      .then(r=>r.ok?r.json():null).catch(()=>null)
      .then(data=>{if(Array.isArray(data?.lines)&&data.lines.length)remember(key,data);return data;})
      .finally(()=>pending.delete(key));
    pending.set(key,task);return task;
  }
  const quality=["#9d9d9d","#ffffff","#1eff00","#0070dd","#a335ee","#ff8000","#e6cc80","#00ccff"];
  const classes={WARRIOR:"#C79C6E",PALADIN:"#F58CBA",HUNTER:"#ABD473",ROGUE:"#FFF569",PRIEST:"#FFFFFF",SHAMAN:"#0070DE",MAGE:"#69CCF0",WARLOCK:"#9482C9",DRUID:"#FF7D0A"};
  let active=null, generation=0, pinned=false, lastPointer="mouse";
  const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
  function position(){
    if(!active||tip.hidden||tip.classList.contains("touch-open"))return;
    const rect=active.getBoundingClientRect(),w=tip.offsetWidth,h=tip.offsetHeight;
    let x=rect.right+9,y=rect.top;
    if(x+w>innerWidth-8)x=rect.left-w-9;
    if(x<8){x=Math.max(8,Math.min(rect.left,innerWidth-w-8));y=rect.bottom+8;if(y+h>innerHeight-8)y=rect.top-h-8;}
    tip.style.left=Math.max(8,Math.min(x,innerWidth-w-8))+"px";
    tip.style.top=Math.max(8,Math.min(y,innerHeight-h-8))+"px";
  }
  function header(target,name,color){
    tip.replaceChildren();
    if(tip.classList.contains("touch-open")){const close=el("button","wow-tooltip-close","Schließen");close.type="button";close.addEventListener("click",hide);tip.append(close);}
    const row=el("div","wow-tooltip-head");
    const icon=target.querySelector("img.wow-icon");
    if(icon){const img=el("img");img.src=icon.src;img.alt="";row.append(img);}
    const title=el("div","wow-tooltip-title",name);title.style.color=color;row.append(title);tip.append(row);
  }
  function line(text,right="",color="",kind=""){
    if(kind==="sp"){tip.append(el("div","wow-tooltip-space"));return;}
    if(kind==="hr"){tip.append(el("div","wow-tooltip-rule"));return;}
    const node=el("div","wow-tooltip-line");
    if(["y","g","gr","r","b"].includes(color))node.classList.add("c-"+color);
    if(["desc","set"].includes(kind))node.classList.add("k-"+kind);
    node.append(el("span","",text||""));if(right)node.append(el("span","",right));tip.append(node);
  }
  function item(target,data){
    const d=target.dataset;
    if(target.closest("[data-recipe-product]")&&data?.lines?.length){
      const name=target.querySelector("strong");
      if(name&&data.name){name.textContent=data.name;name.style.color=quality[data.quality]||quality[1];}
      if(data.name)d.wowName=data.name;
      d.wowQuality=String(data.quality);
      const img=target.querySelector("img.wow-icon");
      if(img&&typeof data.iconUrl==="string"&&data.iconUrl.startsWith("/assets/local/"))img.src=data.iconUrl;
    }
    header(target,data?.name||d.wowName||"Item #"+d.wowItem,quality[data?.quality??Number(d.wowQuality)]||quality[1]);
    let armoryLines=[];
    try{if(d.armoryLines)armoryLines=JSON.parse(d.armoryLines);}catch{}
    if(Array.isArray(armoryLines)&&armoryLines.length){for(const text of armoryLines.slice(0,60))if(typeof text==="string")line(text.slice(0,500));}
    else if(data?.lines?.length){for(const row of data.lines)line(row.t,row.r,row.c,row.k);}
    else {if(d.wowProfession)line(d.wowProfession);line("Item-ID: "+d.wowItem);tip.append(el("div","wow-tooltip-note",data?"Detailwerte momentan nicht verfügbar.":"Itemdaten werden geladen …"));}
    for(const n of data?.notes||[])tip.append(el("div","wow-tooltip-note",n));
    tip.append(el("div","wow-tooltip-footer",armoryLines.length?"Blizzard Armory · Ausgerüstetes Item":"Data by Umbral Market · WoW Forever"));position();
  }
  function character(target){
    const d=target.dataset;
    header(target,d.wowCharacter,classes[d.wowClass]||"#d0d5df");
    line([d.wowLevel?"Stufe "+d.wowLevel:"",d.wowClassLabel||""].filter(Boolean).join(" · ")||"Klasse / Stufe unbekannt");
    if(d.wowRole)line("Raidrolle: "+d.wowRole,"","g");
    if(d.wowSpec)line("Skillung: "+d.wowSpec);
    if(d.wowMain)line("Main: "+d.wowMain);
    if(d.wowProfession)line(d.wowProfession+(d.wowSkill?" · "+d.wowSkill:""),"","y");
    if(d.wowStatus)line("Anmeldestatus: "+d.wowStatus);
    tip.append(el("div","wow-tooltip-footer","Guildsync · Synchronisierte Gildendaten"));position();
  }
  function quest(target,version){
    const d=target.dataset;
    const render=data=>{
      if(active!==target||generation!==version)return;
      header(target,data?.name||d.wowName||"Quest","#ffd100");
      let fallback=[];try{fallback=JSON.parse(d.questLines||"[]");}catch{}
      for(const row of (data?.lines?.length?data.lines:fallback).slice(0,24))if(typeof row==="string")line(row);
      if(!data?.lines?.length&&!fallback.length)line("Details in Wowhead öffnen.");
      tip.append(el("div","wow-tooltip-footer",data?.lines?.length?"Blizzard · Questdaten":"Forever-Questkatalog · Wowhead-Link"));position();
    };
    render(null);
    const url=d.questUrl;
    if(!url||!url.startsWith("/assets/armory/"))return;
    request(url,url).then(render);
  }
  function spell(target){
    const d=target.dataset;
    header(target,d.wowName||"Zauber #"+d.wowSpell,"#ffd100");
    if(d.wowProfession)line(d.wowProfession);
    line("Zauber-ID: "+d.wowSpell);
    tip.append(el("div","wow-tooltip-note","Für dieses Rezept ist kein Gegenstands-Tooltip vorhanden."));
    position();
  }
  function talent(target){
    const d=target.dataset;
    const en=document.documentElement.dataset.wowLanguage==="en";
    const rank=Number(d.talentRank||0),max=Number(d.talentMax||0);
    header(target,d.wowName||"Talent",rank?(max&&rank>=max?"#f2bb59":"#a6e85b"):"#b9bac6");
    line((en?"Rank: ":"Rang: ")+rank+(max?"/"+max:""));
    if(d.talentDescription)line(d.talentDescription,"","y","desc");
    if(!rank)line(en?"Not learned":"Nicht gelernt","","gr");
    tip.append(el("div","wow-tooltip-footer","Blizzard Armory"));position();
  }
  function load(id){
    return request(id,"/assets/wow/item/"+encodeURIComponent(id)+"/tooltip").then(data=>data||{unavailable:true});
  }
  function show(target,keep=false){
    if(active&&active!==target)active.removeAttribute("aria-describedby");
    active=target;pinned=keep;const version=++generation;
    tip.classList.toggle("touch-open",keep&&lastPointer==="touch");
    tip.hidden=false;target.setAttribute("aria-describedby",tip.id);
    if(target.dataset.wowCharacter){character(target);return;}
    if(target.dataset.wowQuest){quest(target,version);return;}
    if(target.dataset.wowTalent){talent(target);return;}
    if(target.dataset.wowSpell){spell(target);return;}
    const id=target.dataset.wowItem;
    item(target,cached(id));
    if(!target.dataset.armoryLines&&/^[1-9]\d{0,9}$/.test(id))load(id).then(data=>{if(active===target&&generation===version)item(target,data);});
  }
  function hide(){if(active)active.removeAttribute("aria-describedby");active=null;pinned=false;generation++;tip.hidden=true;}
  const targetOf=e=>e.target instanceof Element?e.target.closest(selector):null;
  document.addEventListener("pointerdown",e=>{lastPointer=e.pointerType||"mouse";if(!targetOf(e)&&!tip.contains(e.target))hide();},true);
  document.addEventListener("pointerover",e=>{const t=targetOf(e);if(t&&e.pointerType!=="touch"&&!(e.relatedTarget instanceof Node&&t.contains(e.relatedTarget))){show(t);}});
  document.addEventListener("pointerout",e=>{const t=targetOf(e);if(t&&active===t&&!pinned&&!(e.relatedTarget instanceof Node&&t.contains(e.relatedTarget))&&document.activeElement!==t)hide();});
  document.addEventListener("focusin",e=>{const t=targetOf(e);if(t)show(t);});
  document.addEventListener("focusout",e=>{if(active===targetOf(e)&&!pinned&&!tip.contains(e.relatedTarget))hide();});
  document.addEventListener("click",e=>{const t=targetOf(e);if(!t)return;
    if(t.tagName==="A"&&t.dataset.wowCharacter){hide();return;}
    if(t.classList.contains("craft-ref")&&lastPointer!=="touch"){
      e.preventDefault();e.stopPropagation();const details=t.closest("details");if(details)details.open=!details.open;show(t);return;
    }
    if(t.tagName==="BUTTON"||lastPointer==="touch"){e.preventDefault();e.stopPropagation();if(active===t&&pinned)hide();else show(t,true);}
  });
  document.addEventListener("keydown",e=>{if(e.key==="Escape")hide();});
  function imageError(img){
    if(!(img instanceof HTMLImageElement))return;
    if(img.hasAttribute("data-icon-fallback")){
      if(!img.dataset.fallbackUsed&&img.dataset.iconFallback){img.dataset.fallbackUsed="1";img.src=img.dataset.iconFallback;}
      else if(img.dataset.fallbackUsed!=="2"){img.dataset.fallbackUsed="2";img.src="/static/icon-fallback.svg";}
    }else if(img.hasAttribute("data-render-fallback")){
      let options=[];try{options=JSON.parse(img.dataset.renderFallback);}catch{}
      const idx=Number(img.dataset.fallbackUsed||0);
      if(Array.isArray(options)&&idx<options.length&&typeof options[idx]==="string"&&options[idx].startsWith("/assets/local/")){img.dataset.fallbackUsed=String(idx+1);img.src=options[idx];}
      else{img.hidden=true;const msg=img.parentElement.querySelector(".render-unavailable");if(msg)msg.hidden=false;}
    }
  }
  document.addEventListener("error",e=>imageError(e.target),true);
  for(const img of document.querySelectorAll("img[data-icon-fallback],img[data-render-fallback]"))if(img.complete&&!img.naturalWidth)imageError(img);
  addEventListener("resize",position);addEventListener("scroll",position,true);
})();
