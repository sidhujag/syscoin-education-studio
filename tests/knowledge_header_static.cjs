// Inert native static geometry regression. No application JS, APIs, actions
// or external requests. The selected header is supplied directly.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test");
const {chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const root=path.resolve(__dirname,"..");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});

const styles = ["style.css", "knowledge.css"].map(file => {
  const content = fs.readFileSync(path.join(root, "portal", file), "utf8");
  return content;
}).join("\n");

// Header control labels and SVG shapes are from the public static HTML.
// The selected state and sample reading below are fictional and supplied
// directly; none of the controls has an application event handler.
const fixture = '<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">' +
  // The query engine may round a fractional width differently from CSSOM.
  // Probe the expected cutoff independently of the title and its styling.
  '<style>' + styles + '\n@container (width <= 374px){.kb-top{--probe-compact:1}}</style>' +
  '<dialog id="knowledge" class="kb-selected" aria-labelledby="knowledge-title">' +
  '<div class="kb-top">' +
  '<button type="button" id="knowledge-back">‹ Results</button>' +
  '<h2 id="knowledge-title"><svg width="16" height="16" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M12 6C9 4 5 4 2 5v14c3-1 7-1 10 1 3-2 7-2 10-1V5c-3-1-7-1-10 1v14"/></svg>Knowledge</h2>' +
  '<button type="button" id="knowledge-refresh" class="quiet" title="Refresh knowledge" aria-label="Refresh"><svg width="16" height="16" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 11a9 9 0 0 1 15-6l3 3m0-6v6h-6M21 13a9 9 0 0 1-15 6l-3-3m0 6v-6h6"/></svg></button>' +
  '<button type="button" id="knowledge-close" class="icon" aria-label="Close knowledge">×</button>' +
  '</div><div class="kb-body"><div class="kb-browser"></div>' +
  '<section id="knowledge-detail" tabindex="-1"><h3>Fictional educational reading</h3>' +
  '<p class="kb-text">An invented reference for layout measurement only. No source is opened.</p></section></div></dialog>';

const widths = [373.75, 373.9375, 374, 374.0625, 374.25, 375, 390, 414, 450];
const heights = [340, 760];
const scales = [1, 2];

function intersections(a, b, tolerance = 0.5) {
  return a.left < b.right - tolerance && b.left < a.right - tolerance &&
    a.top < b.bottom - tolerance && b.top < a.bottom - tolerance;
}
function inside(a, b, tolerance = 0.5) {
  return a.left >= b.left - tolerance && a.right <= b.right + tolerance &&
    a.top >= b.top - tolerance && a.bottom <= b.bottom + tolerance;
}

async function measure(browser, width, height, scale, hiddenText = [], paint = null) {
  const page = await browser.newPage({
    viewport: { width: 480, height }, offline: true, serviceWorkers: "block",
    reducedMotion: "reduce"
  });
  const requests = [];
  await page.route("**/*", route => { requests.push(route.request().url()); return route.abort(); });
  try {
    if (paint) await page.emulateMedia({forcedColors:paint});
    await page.setContent(fixture);
    await page.evaluate(({ width, height, scale, hiddenText }) => {
      const dialog = document.querySelector("#knowledge");
      // Supply a selected dialog at a fractional content width. The mobile
      // modal rule makes it borderless, and inline width sets the exact probe.
      dialog.style.width = width + "px";
      dialog.style.height = height + "px";
      dialog.showModal();
      window.interactions = [];
      for (const type of ["click", "submit", "input", "change"]) {
        dialog.addEventListener(type, e => { window.interactions.push(type); e.preventDefault(); });
      }
      if (scale !== 1) {
        const nodes = [...dialog.querySelectorAll(".kb-top,.kb-top *")];
        const sizes = nodes.map(n => parseFloat(getComputedStyle(n).fontSize));
        nodes.forEach((n, i) => n.style.setProperty("font-size", sizes[i] * scale + "px", "important"));
      }
      for (const id of hiddenText) dialog.querySelector("#"+id).style.setProperty("font-size", "0px", "important");
    }, { width, height, scale, hiddenText });
    const geometry = await page.evaluate(() => {
      const dialog = document.querySelector("#knowledge");
      const top = dialog.querySelector(".kb-top");
      const title = dialog.querySelector("#knowledge-title");
      const ids = ["knowledge-back", "knowledge-refresh", "knowledge-close"];
      const rect = n => {
        const r = n.getBoundingClientRect();
        return { left:r.left, right:r.right, top:r.top, bottom:r.bottom, width:r.width, height:r.height };
      };
      const textRects = n => {
        const out = [];
        for (const child of n.childNodes) {
          if (child.nodeType === Node.TEXT_NODE && child.textContent.trim()) {
            const range = new Range(); range.selectNodeContents(child);
            out.push(...[...range.getClientRects()].filter(r => r.width && r.height).map(r => ({
              left:r.left, right:r.right, top:r.top, bottom:r.bottom, width:r.width, height:r.height
            })));
          }
        }
        return out;
      };
      const hit = n => {
        const r = rect(n);
        return r.width && r.height && n.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2));
      };
      const titleStyle = getComputedStyle(title);
      const reader = dialog.querySelector("#knowledge-detail"), readerStyle = getComputedStyle(reader);
      const titleHidden = titleStyle.position === "absolute" && titleStyle.clipPath !== "none" && title.clientWidth <= 1;
      return {
        compact: getComputedStyle(top).getPropertyValue("--probe-compact").trim() === "1",
        dialog: rect(dialog), header: rect(top),
        headerClientWidth:top.clientWidth, headerScrollWidth:top.scrollWidth,
        readerContentHeight:Math.max(0,reader.clientHeight-parseFloat(readerStyle.paddingTop)-parseFloat(readerStyle.paddingBottom)),
        readerLineHeight:parseFloat(getComputedStyle(dialog.querySelector(".kb-text")).lineHeight),
        title: { text:title.textContent.trim(), hidden:titleHidden, box:rect(title),
          textRects:textRects(title), icon:rect(title.querySelector("svg")), font:titleStyle.fontSize },
        controls: ids.map(id => {
          const el = dialog.querySelector("#"+id), icon = el.querySelector("svg");
          return { id, label:el.getAttribute("aria-label")||el.textContent.trim(),
            box:rect(el), textRects:textRects(el), icon:icon?rect(icon):null, hit:!!hit(el) };
        }),
        viewport:{left:0,top:0,right:innerWidth,bottom:innerHeight}
      };
    });

    const violations = [];
    const narrow = geometry.compact;
    // The fixture has no border. CSS width strings can round subpixel values.
    if (geometry.dialog.width !== width) violations.push("Dialog width differs from requested width");
    if (Number.isInteger(width) && narrow !== (width <= 374)) violations.push("Unexpected compact header cutoff");
    if (geometry.title.hidden !== narrow) violations.push("Title visibility differs from the reference container query");
    if (geometry.headerScrollWidth > geometry.headerClientWidth + 1) violations.push("Header has horizontal overflow");
    if (height===760&&scale===1&&Math.abs(geometry.header.height-(narrow?54:64))>.5)
      violations.push("Ordinary tall header baseline height changed");
    if (geometry.readerContentHeight + .5 < geometry.readerLineHeight)
      violations.push("Reader content viewport has less than one text line of space");
    for (const c of geometry.controls) {
      if (!c.icon && !c.textRects.length)
        violations.push(c.id + " visible control has no text geometry");
      if (c.id === "knowledge-close" && (c.box.width < 44 || c.box.height < 44))
        violations.push("Knowledge close target smaller than 44px");
      if (!c.hit || !inside(c.box, geometry.header) || !inside(c.box, geometry.dialog) || !inside(c.box, geometry.viewport))
        violations.push(c.id + " clipped or not hit-visible");
      // A glyph can extend beyond its button's line box, but it must never
      // be clipped by the header, dialog, or viewport.
      for (const glyph of [...c.textRects, ...(c.icon?[c.icon]:[])]) {
        if (glyph.left < c.box.left - .5 || glyph.right > c.box.right + .5)
          violations.push(c.id + " glyph extends outside control horizontally");
        if ([geometry.header, geometry.dialog, geometry.viewport].some(box=>glyph.top < box.top - .5 || glyph.bottom > box.bottom + .5))
          violations.push(c.id + " glyph clipped vertically");
      }
    }
    for (let i=0;i<geometry.controls.length;i++) for (let j=i+1;j<geometry.controls.length;j++) {
      if (intersections(geometry.controls[i].box,geometry.controls[j].box))
        violations.push(geometry.controls[i].id+" overlaps "+geometry.controls[j].id);
    }
    if (!geometry.title.hidden) {
      if (!geometry.title.textRects.length)
        violations.push("Visible Knowledge heading has no text geometry");
      for (const glyph of [...geometry.title.textRects, geometry.title.icon]) {
        if (!inside(glyph,geometry.header) || !inside(glyph,geometry.viewport))
          violations.push("Visible Knowledge heading glyph clipped");
        for (const control of geometry.controls) if (intersections(glyph,control.box))
          violations.push("Knowledge heading glyph overlaps "+control.id);
      }
    }
    const focus = [];
    await page.locator("#knowledge-back").focus();
    for (const [key,id] of [["Tab","knowledge-refresh"],["Tab","knowledge-close"],["Shift+Tab","knowledge-refresh"],["Shift+Tab","knowledge-back"]]) {
      await page.keyboard.press(key);
      const actual = await page.locator("#"+id).evaluate(el => {
        const b=el.getBoundingClientRect(), s=getComputedStyle(el);
        return { id:el.id, owned:el===document.activeElement, focusVisible:el.matches(":focus-visible"),
          hit:el.contains(document.elementFromPoint((b.left+b.right)/2,(b.top+b.bottom)/2)),
          outline:s.outlineStyle, outlineWidth:s.outlineWidth };
      });
      focus.push(actual);
      if (!actual.owned||!actual.focusVisible||!actual.hit||actual.outline!=="solid"||!(parseFloat(actual.outlineWidth)>=2))
        violations.push(id+" native keyboard focus not visibly outlined");
    }
    const ink=[];
    if (paint) {
      // Geometry and hit testing cannot detect fully transparent text. Blank
      // only the direct text nodes, leaving the SVG, focus ring and control
      // background/borders painted. The compact hidden title is intentional.
      const labels=[...(!geometry.title.hidden?[{id:"knowledge-title",textRects:geometry.title.textRects}]:[]),
        ...geometry.controls.filter(c=>c.id==="knowledge-back"||c.id==="knowledge-close")];
      for(const label of labels){
        if(!label.textRects.length)continue; // The geometry oracle already reports this.
        const target=page.locator("#"+label.id),shot=()=>target.screenshot({animations:"disabled",caret:"hide",scale:"css"});
        const layout=()=>target.evaluate(el=>{
          const rect=r=>[r.left,r.top,r.width,r.height],box=el.getBoundingClientRect();
          const nodes=[...el.childNodes].flatMap(n=>n.nodeType===Node.TEXT_NODE?[n]:n.matches?.("[data-text-mask]")?[...n.childNodes]:[]);
          const text=nodes.filter(n=>n.textContent.trim()).flatMap(n=>{const range=new Range();range.selectNodeContents(n);return [...range.getClientRects()].filter(r=>r.width&&r.height).map(rect);});
          return {box:rect(box),text,icon:el.querySelector("svg")?rect(el.querySelector("svg").getBoundingClientRect()):null,focus:el===document.activeElement};
        });
        const original=await layout(),markup=await target.innerHTML(),style=await target.getAttribute("style"),before=await shot();
        const count=await target.evaluate(el=>{
          const nodes=[...el.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE&&n.textContent.trim());
          for(const n of nodes){const span=document.createElement("span");span.dataset.textMask="";span.style.display="contents";n.before(span);span.append(n);}
          return nodes.length;
        });
        assert.ok(count,label.id+" has direct text nodes");assert.deepEqual(await layout(),original);
        const wrapped=await shot();restoredRaster(await rasterChange(page,before,wrapped));
        // visibility also masks text in forced colors, unlike transparent color.
        await target.locator(":scope > [data-text-mask]").evaluateAll(els=>els.forEach(e=>e.style.visibility="hidden"));
        const blank=await shot();assert.deepEqual(await layout(),original);
        await target.locator(":scope > [data-text-mask]").evaluateAll(els=>els.forEach(e=>e.replaceWith(...e.childNodes)));
        assert.equal(await target.innerHTML(),markup);assert.equal(await target.getAttribute("style"),style);assert.deepEqual(await layout(),original);
        const region={left:Math.floor(Math.min(...original.text.map(r=>r[0]))-original.box[0])-2,
          right:Math.ceil(Math.max(...original.text.map(r=>r[0]+r[2]))-original.box[0])+2,
          top:Math.floor(Math.min(...original.text.map(r=>r[1]))-original.box[1])-2,
          bottom:Math.ceil(Math.max(...original.text.map(r=>r[1]+r[3]))-original.box[1])+2};
        const change=await rasterChange(page,wrapped,blank,region);
        ink.push({id:label.id,change});
        if(!change.sameSize||change.alphaChanged||change.insideChanged<8||change.insideMaxRGB<32||change.outsideMaxRGB>2)
          violations.push(label.id+" has no isolated visible text ink");
        restoredRaster(await rasterChange(page,before,await shot()));
      }
    }
    const interactions = await page.evaluate(()=>window.interactions);
    if (interactions.length || requests.length) violations.push("Unexpected activation or network attempt");
    return { requested:{width,height,scale}, geometry, focus, interactions, requests, violations, ink };
  } finally {
    await page.close();
  }
}


for(const height of heights)for(const width of widths)for(const scale of scales)
  test("Passive Knowledge selected header contains all controls and title glyphs at "+width+"x"+height+" text="+scale,async()=>{
    const result=await measure(browser,width,height,scale);
    assert.deepEqual(result.violations,[],JSON.stringify(result));
  });

test("Passive Knowledge header detects missing visible title glyphs", async()=>{
  const result=await measure(browser,450,760,1,["knowledge-title"]);
  assert.deepEqual(result.violations,["Visible Knowledge heading has no text geometry"],JSON.stringify(result));
});

test("Passive Knowledge header detects missing visible control glyphs", async()=>{
  const result=await measure(browser,450,760,1,["knowledge-back","knowledge-close"]);
  assert.deepEqual(result.violations,[
    "knowledge-back visible control has no text geometry",
    "knowledge-close visible control has no text geometry"
  ],JSON.stringify(result));
});

for(const [width,height] of [[374,340],[450,760]])for(const scale of [1,2])for(const forcedColors of ["none","active"])
  test("Passive Knowledge header paints visible text at "+width+"x"+height+" text="+scale+" "+forcedColors,async()=>{
    const result=await measure(browser,width,height,scale,[],forcedColors);
    assert.deepEqual(result.violations,[],JSON.stringify(result));
    assert.deepEqual(result.ink.map(x=>x.id),width===374?["knowledge-back","knowledge-close"]:["knowledge-title","knowledge-back","knowledge-close"]);
  });
