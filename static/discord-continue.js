"use strict";
const link = document.getElementById("discord-continue");
if (link) {
    const target = new URL(link.href);
    if (target.origin === "https://discord.com" && target.pathname === "/oauth2/authorize") window.location.replace(target.href);
}
