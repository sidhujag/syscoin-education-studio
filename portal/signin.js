"use strict";
const feedback = document.getElementById("feedback");
const confirmOwner = new URLSearchParams(location.search).has("confirm");
if (confirmOwner) document.getElementById("welcome").textContent = "Confirm your account";
async function send(op, body) {
  const r = await fetch("/api/studio?op="+op, {method:"POST", headers:{"Content-Type":"application/json","X-Studio-Request":"1"},
    cache:"no-store", redirect:"error", body:JSON.stringify(body), signal:AbortSignal.timeout(18000)});
  if (!r.ok) throw Error(r.status === 403 ? "That account is not authorized for this Studio." : "Sign-in is unavailable. Try again.");
  return r.json();
}
function failed(message) {
  feedback.textContent = message;
  document.getElementById("retry").hidden = false;
}
document.getElementById("retry").onclick = () => location.reload();
async function setup() {
  try {
    const {nonce, client_id} = await send("nonce", {});
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    const ready = new Promise((resolve,reject) => { script.onload = resolve; script.onerror = reject; });
    document.head.append(script);
    await ready;
    google.accounts.id.initialize({client_id, nonce, auto_select:false,
      callback: async ({credential}) => {
        feedback.textContent = "Verifying your account…";
        try {
          await send("login", {credential});
          const member=confirmOwner&&new URLSearchParams(location.hash.slice(1)).get("member");
          const back=/^#channel=[1-9][0-9]{0,17}$/.test(location.hash)?"/"+location.hash:
            location.hash==="#activity"?"/#activity":"/#settings";
          location.replace(member ? "/#member="+encodeURIComponent(member) : confirmOwner ? back : "/");
        } catch (e) { failed(e.message); }
      }
    });
    google.accounts.id.renderButton(document.getElementById("google"), {type:"standard",size:"large",theme:"filled_black",shape:"pill"});
    feedback.textContent = "";
  } catch { failed("Studio could not connect to sign-in. Check your connection and try again."); }
}
setup();
