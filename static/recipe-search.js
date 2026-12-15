(() => {
  "use strict";
  for (const form of document.querySelectorAll("[data-recipe-search]")) {
    const layout=form.closest(".shared-professions");
    const status=form.querySelector("[data-recipe-status]");
    let results=layout.querySelector("[data-recipe-results]");
    if(!results||!window.fetch||!window.AbortController)return;
    const submit=form.querySelector("[data-recipe-submit]");
    submit.hidden=true;
    let timer, controller, revision=0;
    function url(){
      const target=new URL(form.action,location.href);
      for(const [key,value] of new FormData(form))if(typeof value==="string"&&value.trim())target.searchParams.set(key,value.trim());
      return target;
    }
    function syncSidebar(target){
      for(const link of layout.querySelectorAll("[data-recipe-profession]")){
        const value=link.dataset.recipeProfession;
        const href=new URL(target);
        if(value)href.searchParams.set("profession",value);
        else href.searchParams.delete("profession");
        link.href=href.toString();
        link.classList.toggle("selected",(target.searchParams.get("profession")||"")===value);
      }
    }
    async function refresh(target,version){
      controller=new AbortController();
      results.setAttribute("aria-busy","true");
      status.textContent=form.dataset.loading;
      try{
        const endpoint=new URL(target);
        if(form.hasAttribute("data-guild-recipe-search"))endpoint.searchParams.set("recipe_results","1");
        const response=await fetch(endpoint,{signal:controller.signal,credentials:"same-origin",headers:{"Accept":"text/html"}});
        if(!response.ok||response.redirected)throw Error("search");
        const documentResult=new DOMParser().parseFromString(await response.text(),"text/html");
        const next=documentResult.querySelector("[data-recipe-results]");
        if(!next)throw Error("missing results");
        if(version!==revision)return;
        // A pinned tooltip must not keep referring to a removed recipe.
        document.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape"}));
        results.replaceWith(document.importNode(next,true));
        results=layout.querySelector("[data-recipe-results]");
        status.textContent="";
        history.replaceState(history.state,"",target);
        syncSidebar(target);
      }catch(error){
        if(error.name!=="AbortError"&&version===revision)status.textContent=form.dataset.error;
      }finally{
        if(version===revision)results.removeAttribute("aria-busy");
      }
    }
    function schedule(delay=160,target=url()){
      clearTimeout(timer);
      if(controller)controller.abort();
      const version=++revision;
      results.setAttribute("aria-busy","true");
      timer=setTimeout(()=>refresh(target,version),delay);
    }
    layout.addEventListener("click",event=>{
      const link=event.target.closest("[data-recipe-page]");
      if(!link||!results.contains(link)||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
      event.preventDefault();
      schedule(0,new URL(link.href,location.href));
    });
    form.addEventListener("input",event=>{if(!event.isComposing&&event.target.matches("input[type=search]"))schedule();});
    form.addEventListener("compositionend",event=>{if(event.target.matches("input[type=search]"))schedule();});
    form.addEventListener("change",event=>{if(event.target.matches("select"))schedule(0);});
    form.addEventListener("submit",event=>{event.preventDefault();schedule(0);});
    form.querySelector("[data-recipe-reset]").addEventListener("click",event=>{
      if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
      event.preventDefault();
      for(const input of form.querySelectorAll("input[type=search],select"))input.value="";
      schedule(0);
    });
    for(const link of layout.querySelectorAll("[data-recipe-profession]")){
      link.addEventListener("click",event=>{
        if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
        event.preventDefault();
        form.elements.profession.value=link.dataset.recipeProfession;
        schedule(0);
      });
    }
  }
})();
