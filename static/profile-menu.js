(() => {
  "use strict";
  const menu=document.getElementById("profile-menu");
  if(!menu)return;
  const trigger=menu.querySelector("summary");
  document.addEventListener("pointerdown",e=>{if(menu.open&&!menu.contains(e.target))menu.open=false;});
  document.addEventListener("keydown",e=>{if(e.key==="Escape"&&menu.open){menu.open=false;trigger.focus();}});
  const avatar=menu.querySelector(".profile-avatar img");
  if(avatar){
    const fallback=()=>{avatar.hidden=true;};
    avatar.addEventListener("error",fallback);
    if(avatar.complete&&!avatar.naturalWidth)fallback();
  }
})();
