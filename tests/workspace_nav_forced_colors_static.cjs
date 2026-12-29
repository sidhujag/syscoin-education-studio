// Inert Workspace navigation labels: actual native paint/keyboard focus,
// not route activation, account data, app code, actions or network.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core"),css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
const {rasterChange}=require("./support/static_raster.cjs");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const selected of ["team","settings","channels"])for(const forcedColors of ["active","none"])test("Workspace current route marker "+width+" "+selected+" "+forcedColors,async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.emulateMedia({forcedColors});
 await p.setContent('<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body><header><div class="shell mast"><span class="brand">Syscoin <b>Studio</b></span><nav id="nav" aria-label="Workspace"><button type="button" data-view="team">Team</button><button type="button" id="show-chats" '+(selected==="channels"?"hidden":"")+'>Chats</button><button type="button" data-view="channels" id="human-channels" '+(selected==="channels"?"":"hidden")+'>Channels</button><button type="button" data-view="settings" id="prefs" '+(selected==="channels"?"hidden":"")+'>Settings</button></nav></div></header><main class="shell"><h1>Fictional workspace</h1></main></body></html>');
 assert.equal(await p.evaluate(()=>matchMedia("(forced-colors:active)").matches),forcedColors==="active");
 const target=p.locator('[data-view="'+selected+'"]'),other=p.locator('[data-view="'+(selected==="team"?"settings":"team")+'"]');
 if(selected==="team"&&await other.isHidden())throw Error("Inactive route fixture missing.");
 const details=el=>{const s=getComputedStyle(el),b=el.getBoundingClientRect(),r=new Range();r.selectNodeContents(el);const text=r.getBoundingClientRect();return {line:s.textDecorationLine,thickness:s.textDecorationThickness,fg:s.color,bg:s.backgroundColor,border:s.borderTopColor,outline:s.outlineStyle,outlineWidth:s.outlineWidth,focus:el===document.activeElement,visible:b.top>=0&&b.bottom<=innerHeight&&b.left>=0&&b.right<=innerWidth&&text.width>0&&text.left>=b.left&&text.right<=b.right,rect:{width:b.width,height:b.height}}};
 await p.mouse.move(width-1,339);
 // Compare the same native label in exactly the same geometry with and
 // without aria-current, not two differently shaped words.
 const idle=await target.evaluate(details),idleImage=await target.screenshot({animations:"disabled"});
 await target.evaluate(e=>e.setAttribute("aria-current","page"));await p.waitForTimeout(180);
 const chosen=await target.evaluate(details),chosenImage=await target.screenshot({animations:"disabled"});
 const samePixels=idleImage.equals(chosenImage);
 await target.evaluate(e=>e.style.setProperty("text-decoration-line","none","important"));
 const bare=await target.screenshot({animations:"disabled"});
 await target.evaluate(e=>e.style.removeProperty("text-decoration-line"));
 const marker=await rasterChange(p,bare,chosenImage);
 assert.ok(marker.sameSize&&marker.changed>3&&marker.maxRGB>2,"Visible current-page underline: "+JSON.stringify(marker));
 assert.ok(idle.visible&&chosen.visible);assert.deepEqual(chosen.rect,idle.rect);
 // Reach another native control using real Tab. Nothing is activated.
 for(let i=0;i<5&&!await other.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 const focused=await other.evaluate(details),still=await target.evaluate(details);
 console.log("NAV",JSON.stringify({width,selected,forcedColors,idle,chosen,focused,still,samePixels}));
 assert.ok(focused.focus&&focused.outline==="solid"&&parseFloat(focused.outlineWidth)>=2);
 assert.equal(focused.line,"none");
 assert.equal(samePixels,false,"A current route must have different native paint");
 assert.equal(chosen.line,"underline");assert.equal(still.line,"underline");
 assert.ok(parseFloat(chosen.thickness)>=2);
 if(forcedColors==="none")assert.notEqual(chosen.bg,idle.bg);
 assert.deepEqual(requests,[]);
});
