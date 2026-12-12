"use strict";
const link = document.getElementById("bnet-continue");
if (link) {
    const target = new URL(link.href);
    if (target.origin === "https://oauth.battle.net" && target.pathname === "/authorize") {
        window.location.replace(target.href);
    }
}
