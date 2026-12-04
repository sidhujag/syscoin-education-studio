"use strict";
const field = id => document.getElementById(id);
async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw Error(data.error || "Request failed.");
  return data;
}
function article(parent, title, detail, link) {
  const node = document.createElement("article");
  const label = document.createElement(link ? "a" : "strong");
  label.textContent = title;
  if (link && link.startsWith("https://github.com/")) { label.href = link; label.target = "_blank"; label.rel = "noopener noreferrer"; }
  const text = document.createElement("p");
  text.textContent = detail;
  node.append(label,text);
  parent.append(node);
}
async function refresh() {
  const data = await request("/api/learning");
  const schedule = data.schedule;
  field("hours").value = schedule.hours;
  field("mode").value = schedule.mode;
  field("mode").querySelector('option[value="openai"]').textContent = data.model_provider === "codex" ? "Codex plan" : "OpenAI API";
  field("enabled").checked = Boolean(schedule.enabled);
  field("schedule-status").textContent = !schedule.enabled ? "Paused." :
    schedule.mode === "openai" && !data.openai_available ? "Waiting for live model access and a reviewed campaign." :
    schedule.error ? schedule.error : schedule.last_topic ? "Last follow-up: " + schedule.last_topic : "Waiting for a completed campaign with a new question.";
  field("analytics").disabled = !data.postmill_available;
  field("postmill-status").textContent = data.postmill_available ? "Postmill connection configured." : "Set POSTMILL_URL and POSTMILL_API_KEY to connect your workspace.";
  for (const id of ["notes","tools","discoveries"]) field(id).replaceChildren();
  for (const item of data.notes) article(field("notes"),item.topic || item.kind,item.body);
  for (const [title, detail] of Object.entries(data.tools)) article(field("tools"),title.replaceAll("_"," "),detail);
  for (const discovery of data.discoveries) {
    for (const item of discovery.results) article(field("discoveries"),item.repo,[item.license, item.description].filter(Boolean).join(" · "),item.url);
  }
}
async function submit(path, data, done, btn) {
  btn.disabled = true;
  field("feedback").textContent = "Working…";
  try {
    const result = await request(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)});
    await refresh();
    field("feedback").textContent = result.results?.length === 0 ? "No licensed repositories matched that query." : done;
  } catch (error) { field("feedback").textContent = error.message; }
  finally { btn.disabled = false; }
}
field("note").onsubmit = e => {e.preventDefault(); submit("/api/learning/notes",{topic:field("topic").value,body:field("body").value},"Feedback saved for the next planner.",e.submitter);};
field("scout").onsubmit = e => {e.preventDefault(); submit("/api/learning/discover",{query:field("query").value},"Search results saved.",e.submitter);};
field("schedule").onsubmit = e => {e.preventDefault(); submit("/api/learning/schedule",{enabled:field("enabled").checked,mode:field("mode").value,hours:Number(field("hours").value)},"Follow-up settings saved.",e.submitter);};
field("analytics").onclick = e => submit("/api/postmill/sync",{},"Audience snapshot saved.",e.target);
refresh().catch(error => field("feedback").textContent = error.message);
