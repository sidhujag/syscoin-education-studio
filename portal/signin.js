"use strict";
const feedback = document.getElementById("feedback");
const retry = document.getElementById("retry");
const welcome = document.getElementById("welcome");
const confirmOwner = new URLSearchParams(location.search).has("confirm");
if (confirmOwner) welcome.textContent = "Confirm your account";
async function send(op, body) {
  const r = await fetch("/api/studio?op="+op, {method:"POST", headers:{"Content-Type":"application/json","X-Studio-Request":"1"},
    cache:"no-store", redirect:"error", body:JSON.stringify(body), signal:AbortSignal.timeout(18000)});
  if (!r.ok) throw Error(r.status === 403 ? "That account is not authorized for this Studio." : "Sign-in is unavailable. Try again.");
  return r.json();
}
function failed(message) {
  feedback.textContent = message;
  retry.hidden = false;
}
retry.onclick = () => location.reload();
async function setup() {
  try {
    const {nonce, client_id} = await send("nonce", {});
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    const ready = new Promise((resolve,reject) => { script.onload = resolve; script.onerror = reject; });
    document.head.append(script);
    // A slow widget is not a failed sign-in. Keep waiting, but make the
    // existing page reload available without silently retrying any request.
    const slow = setTimeout(() => {
      feedback.textContent = "Sign-in is taking longer than expected.";
      retry.hidden = false;
    }, 10000);
    try { await ready; } finally { clearTimeout(slow); }
    google.accounts.id.initialize({client_id, nonce, auto_select:false,
      callback: async ({credential}) => {
        feedback.textContent = "Verifying your account…";
        try {
          await send("login", {credential});
          if(!confirmOwner&&location.hash.startsWith("#chat=")){
            const {parseChatLink}=await import("./ui.js");
            if(parseChatLink(location.hash))return location.replace("/"+location.hash);
          }
          const member=confirmOwner&&new URLSearchParams(location.hash.slice(1)).get("member");
          const back=/^#channel=[1-9][0-9]{0,17}$/.test(location.hash)?"/"+location.hash:
            location.hash==="#activity"?"/#activity":"/#settings";
          location.replace(member ? "/#member="+encodeURIComponent(member) : confirmOwner ? back : "/");
        } catch (e) { failed(e.message); }
      }
    });
    google.accounts.id.renderButton(document.getElementById("google"), {type:"standard",size:"large",theme:"filled_black",shape:"pill"});
    if (document.activeElement === retry) {
      feedback.textContent = "Sign-in is ready.";
      welcome.focus();
    } else feedback.textContent = "";
    retry.hidden = true;
  } catch { failed("Studio could not connect to sign-in. Check your connection and try again."); }
}
setup();
