"use strict";
(() => {
  // The preview and the PNG share the same pixels. All type and artwork are local.
  const width = 1080, height = 1350, margin = 68, column = width - margin * 2;
  const sans = '"Helvetica Neue", Arial, sans-serif';
  const mono = 'Menlo, Consolas, monospace';
  const ink = "#061f59", blue = "#165aff", ice = "#ccefff", white = "#ffffff";
  const disclosure = "Syscoin Studio";
  const twoDigits = number => String(number).padStart(2, "0");

  function type(ctx, size, weight = 500, family = sans, tracking = 0) {
    ctx.font = weight + " " + size + "px " + family;
    ctx.letterSpacing = tracking * size + "px";
  }

  // Preserve even long identifiers. Only source labels may be abbreviated.
  function lines(ctx, text, limit) {
    const rows = [];
    let row = "";
    const fits = value => ctx.measureText(value).width <= limit;
    for (const word of text.trim().split(/\s+/)) {
      const next = row ? row + " " + word : word;
      if (fits(next)) {
        row = next;
        continue;
      }
      if (row) rows.push(row);
      row = word;
      if (!fits(word)) {
        row = "";
        for (const char of word) {
          if (row && !fits(row + char)) {
            rows.push(row);
            row = "";
          }
          row += char;
        }
      }
    }
    if (row) rows.push(row);
    return rows;
  }

  function paragraph(ctx, text, heading) {
    const weight = heading ? 700 : 400, tracking = heading ? -.034 : -.012;
    for (let size = heading ? 104 : 50; size >= 24; size -= 2) {
      type(ctx, size, weight, sans, tracking);
      let rows = lines(ctx, text, column);
      const leading = Math.ceil(size * (heading ? 1.02 : 1.23));
      if (rows.length * leading > (heading ? 290 : 308)) continue;
      // Let a short final line borrow words from earlier lines.
      if (heading || ctx.measureText(rows.at(-1)).width < column * .27) {
        for (let w = column - 18; w > column * .54; w -= 18) {
          const balanced = lines(ctx, text, w);
          if (balanced.length !== rows.length) break;
          rows = balanced;
        }
      }
      return {
        height: rows.length * leading,
        draw(y, color) {
          type(ctx, size, weight, sans, tracking);
          ctx.fillStyle = color;
          rows.forEach((row, i) => ctx.fillText(row, margin, y + size * .8 + i * leading));
        },
      };
    }
    throw Error("This slide needs shorter copy before it can be exported.");
  }

  function sourceLabel(ctx, label, limit) {
    // Allow a little width compression before shortening a source. If it
    // still cannot fit, prefer whole words. The panel keeps the full title.
    if (ctx.measureText(label).width <= limit * 1.1) return label;
    const chars = Array.from(label);
    while (chars.length && ctx.measureText(chars.join("") + "…").width > limit) chars.pop();
    const prefix = chars.join("").trimEnd();
    const end = prefix.lastIndexOf(" ");
    return (end > prefix.length * .6 ? prefix.slice(0,end) : prefix) + "…";
  }

  async function mark(path) {
    const image = new Image(100, 100);
    image.src = path;
    await image.decode();
    return image;
  }

  // A trial belongs in the heading. Numbers buried in explanatory text
  // can be digest lengths, versions, amounts, or alternative examples.
  function miningTrial({title, body}, caps, question) {
    const explicit = title.match(/^(?:(?:now )?try (?:a )?)?(?:parent )?hash of (0|[1-9]\d{0,3})[.?!]?$/i);
    if (question) return explicit ? Number(explicit[1]) : null;
    const trial = explicit || title.match(/^(?:now )?try (0|[1-9]\d{0,3})[.?!]?$/i) ||
      title.match(/^(0|[1-9]\d{0,3}) (?:clears|meets|passes)(?: just| only)? (?:one|both|neither) (?:limits?|targets?)[.?!]?$/i);
    if (!trial || /\d/.test(body)) return null;
    const value = Number(trial[1]);
    const within = Object.keys(caps).filter(chain => value <= caps[chain]);
    const copy = (title+" "+body).toLowerCase();
    const counts = {neither:0, no:0, one:1, both:2, two:2};
    let stated = false;
    for (const [,word] of copy.matchAll(/\b(neither|no|one|both|two) (?:limits?|targets?)\b/g)) {
      if (counts[word] !== within.length) return null;
      stated = true;
    }
    // Check the named network as well as the count. Leave ambiguous
    // or negative wording to the standard illustration.
    if (/\b(?:not|doesn't|doesn’t|never|except)\b/.test(copy)) return null;
    const named = /\b(only )?(?:the )?(syscoin|bitcoin)(?:['’]s)? (?:target |limit )?(?:is |was |can )?(met|meets|passes|clears|accepts?|misses|fails|rejects?)\b/g;
    for (const [,only,network,verb] of copy.matchAll(named)) {
      const positive = !/^(?:miss|fail|reject)/.test(verb);
      if (within.includes(network) !== positive || (only && within.length !== 1)) return null;
      stated = true;
    }
    return explicit || stated ? value : null;
  }

  // Plot only explicit, illustrative upper bounds, never figures inferred from
  // real target bits, fees or a historic reading. One scale for the whole set.
  function miningFrames(slides) {
    const mining = s => s.sources.some(source => ["auxpow-target", "bitcoin-mining"].includes(source.id));
    if (!slides.some(s => s.sources.some(source => source.id === "auxpow-target"))) return [];
    const bounds = /\b(syscoin|bitcoin) (?:requires|allows|accepts) ([1-9]\d{0,3}) or (?:less|lower)\b/gi;
    const limits = slides.flatMap(({body}) => [...body.matchAll(bounds)]);
    if (limits.length !== 2 || limits[0][1].toLowerCase() === limits[1][1].toLowerCase()) return [];
    const example = slides.findIndex(s => mining(s) && [...s.body.matchAll(bounds)].length === 2 &&
      /\b(?:imagine|suppose|example|imaginary|toy|assume)\b/i.test(s.body));
    if (example < 0) return [];
    const caps = Object.fromEntries(limits.map(([,chain,limit]) => [chain.toLowerCase(),Number(limit)]));
    const frames = slides.map((slide,i) => {
      if (!mining(slide)) return null;
      if (i < example) {
        return /\bmerge(?:d)? mining\b/i.test(slide.title+" "+slide.body) ? {intro:true} : null;
      }
      const value = miningTrial(slide,caps,i === example);
      if (value === null) return null;
      const reveal = i > example;
      const describe = limit => !reveal ? "" : value <= limit ? " (within limit)" : " (too high)";
      const description = "Example hash "+value+". Syscoin limit "+caps.syscoin+describe(caps.syscoin)+
        ". Bitcoin limit "+caps.bitcoin+describe(caps.bitcoin)+".";
      return {caps, value, reveal, description};
    });
    if (!frames[example]?.caps) return [];
    const max = Math.max(caps.syscoin, caps.bitcoin, ...frames.map(f => f?.value || 0));
    // Tiny intervals cannot be distinguished in the phone preview.
    if (Math.min(caps.syscoin, caps.bitcoin) * 50 < max) return [];
    for (const frame of frames) if (frame?.caps) frame.max = max;
    return frames;
  }

  function miningArt(ctx, frame, top, bottom, dark, sys) {
    const text = dark ? white : ink;
    const dim = dark ? "#b7d9ff" : "#365989";
    const sysColor = dark ? "#56edff" : blue, btcColor = dark ? "#ffb363" : "#de6911";
    const disk = (x, y, radius, color) => {
      ctx.beginPath(); ctx.arc(x,y,radius,0,Math.PI*2);
      ctx.fillStyle = color; ctx.fill();
    };
    const label = (value,x,y,size,color=text,family=sans) => {
      type(ctx,size,700,family,-.018);
      ctx.fillStyle = color; ctx.fillText(value,x,y);
    };
    const stripe = (a,b,y,h,color) => {
      ctx.fillStyle = color; ctx.fillRect(a,y-h/2,b-a,h);
    };
    function badge(btc,x,y,r) {
      disk(x,y,r,btc ? "#f58a13" : white);
      if (!btc) ctx.drawImage(sys,x-r,y-r,r*2,r*2);
      else {
        ctx.save(); ctx.translate(x,y); ctx.rotate(.22);
        label("B",0,0,r*1.52,white);
        for (const dx of [-.19,.09]) stripe(r*(dx-.058),r*(dx+.058),0,r*1.46,white);
        ctx.restore();
      }
    }
    ctx.save();
    ctx.textBaseline = "middle"; ctx.textAlign = "center";
    ctx.translate(width/2,(top+bottom)/2);
    if (frame.intro) {
      const scale = Math.min(1,(bottom-top)/350);
      ctx.scale(scale,scale);
      for (const side of [-1,1]) {
        const x = side*334, color = side < 0 ? sysColor : btcColor;
        for (const y of [-22,0,22]) {
          stripe(side*94,side*241,y-28,3,color+"72");
          disk(side*(y+167),y-28,6,color);
        }
        for (const r of [118,101]) disk(x,-28,r,color+"24");
        badge(side>0,x,-28,81);
        label(side<0 ? "Syscoin" : "Bitcoin",x,136,43);
      }
      disk(0,-28,108,text+"23"); disk(0,-28,90,text);
      label("#",0,-25,118,dark ? ink : white);
      label("One hash",0,136,43);
    } else {
      const height = Math.min(bottom-top-24,442);
      const x = n => -201 + 446*n/frame.max;
      const cursor = x(frame.value);
      const dot = height * .052;
      const topY = -.35*height, bottomY = .40*height;
      ctx.beginPath(); ctx.moveTo(cursor,topY); ctx.lineTo(cursor,bottomY);
      ctx.setLineDash([8,8]); ctx.strokeStyle = dim; ctx.lineWidth = 3; ctx.stroke();
      ctx.setLineDash([]);
      const tag = "HASH "+frame.value, center = Math.min(cursor,190);
      ctx.beginPath(); ctx.roundRect(center-109,topY-32,218,64,14);
      ctx.fillStyle = text; ctx.fill();
      label(tag,center,topY,35,dark ? ink : white,mono);
      label("LIMIT",376,topY,32,dim,mono);
      for (const btc of [false,true]) {
        const limit = btc ? frame.caps.bitcoin : frame.caps.syscoin;
        const y = (btc ? .245 : -.06)*height;
        const color = btc ? btcColor : sysColor;
        badge(btc,-429,y,36);
        label(btc ? "Bitcoin" : "Syscoin",-311,y,39);
        stripe(x(0),x(frame.max),y,24,dim+"33");
        for (let i=0; i<=10; i++) {
          const tick = x(frame.max*i/10);
          stripe(tick-1,tick+1,y,43,dim+"6b");
        }
        stripe(x(0),x(limit),y,24,color);
        stripe(x(limit)-3,x(limit)+3,y,56,color);
        disk(cursor,y,dot+4,dark ? ink : white);
        label(String(limit),376,y,46,text,mono);
        if (frame.reveal) {
          const pass = frame.value <= limit;
          disk(cursor,y,dot,pass ? "#60f3d5" : "#ffbb9f");
          ctx.save(); ctx.translate(cursor,y); ctx.scale(dot/20,dot/20);
          ctx.lineWidth = 5; ctx.strokeStyle = ink; ctx.lineJoin = ctx.lineCap = "round";
          ctx.beginPath();
          if (pass) { ctx.moveTo(-10,0); ctx.lineTo(-3,7); ctx.lineTo(10,-8); }
          else { ctx.moveTo(-7,-7); ctx.lineTo(7,7); ctx.moveTo(-7,7); ctx.lineTo(7,-7); }
          ctx.stroke(); ctx.restore();
        } else disk(cursor,y,dot,text);
      }
    }
    ctx.restore();
  }

  function slideArt(slides) {
    const subjects = [
      ["layers", /batch|layer|blob|byte|execution|data|rollup|contract|nevm|edgechain/i],
      ["split", /bitcoin|auxpow|mining|miner|target|parent header|merged|two networks/i],
      ["network", /sentr|operator|quorum|network|node|finality|chainlock|agent|consensus/i],
      ["tree", /merkle|branch|coinbase|root|commitment|tree/i],
      ["key", /signature|quantum|key\b|signing|encrypt|wallet|authoriz|shrincs/i],
      ["lens", /hash|digest|check|verif|evidence|inspect|file|proof/i],
      ["server", /integrity|availab|archive|recover|retention|storage|store|publish/i],
      ["receipt", /receipt|payment|fees?|reward|cost|transaction|credit|settle|issuance|gas/i],
    ];
    const used = new Set();
    return slides.map(({title, body}) => {
      const score = ([name, pattern]) => (pattern.test(title) ? 4 : 0) +
        (pattern.test(body) ? 2 : 0) - (used.has(name) ? 7 : 0);
      const [name] = [...subjects].sort((a, b) => score(b) - score(a))[0];
      used.add(name);
      return name;
    });
  }

  // A small set of orthographic still lifes. All geometry here is centred on
  // the illustration, in a 1080 × 460 drawing area between the two text blocks.
  function illustrate(ctx, subject, top, bottom, dark, orange) {
    const accent = orange ? "#ff812c" : "#49edff";
    const hot = orange ? "#ffd19c" : "#a6f9ff";
    const shadow = dark ? "#00113b66" : "#0a4fdb38";
    const edge = dark ? "#98d6ff" : "#417bfa";
    const guide = dark ? "#9ccfff56" : "#1463dd52";
    const shade = (x, y, dx, dy, ...colors) => {
      const fill = ctx.createLinearGradient(x, y, dx, dy);
      colors.forEach((color, i) => fill.addColorStop(i / (colors.length - 1), color));
      return fill;
    };
    const at = (x, y, turn, draw) => {
      ctx.save(); ctx.translate(x, y); ctx.rotate(turn); draw(); ctx.restore();
    };
    const paint = (fill, stroke, size = 2) => {
      if (fill) { ctx.fillStyle = fill; ctx.fill(); }
      if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = size; ctx.stroke(); }
    };
    const line = (points, stroke, size = 2, fill = null) => {
      ctx.beginPath(); ctx.moveTo(...points[0]);
      points.slice(1).forEach(point => ctx.lineTo(...point));
      if (fill) ctx.closePath();
      paint(fill, stroke, size);
    };
    const ellipse = (x, y, rx, ry, fill, stroke, size) => {
      ctx.beginPath(); ctx.ellipse(x, y, rx, ry, 0, 0, Math.PI * 2);
      paint(fill, stroke, size);
    };
    const box = (x, y, w, h, radius, fill, stroke, size) => {
      ctx.beginPath(); ctx.roundRect(x, y, w, h, radius); paint(fill, stroke, size);
    };
    const chip = (x, y, a, b, core = false) => {
      const half = a * .49;
      at(x, y, 0, () => {
        line([[-a,0],[0,half],[0,half+b],[-a,b]], edge, 1.7, shade(-a,0,0,b,blue,ink));
        line([[0,half],[a,0],[a,b],[0,half+b]], edge, 1.7, shade(a,0,a/3,b,ink,"#0730ae"));
        ctx.save(); ctx.transform(1, .49, -1, .49, 0, 0);
        box(-a/2,-a/2,a,a,2,core ? shade(-a/2,0,a/2,0,hot,accent) : shade(-a/2,0,a/2,0,ice,"#4790ff"),white);
        if (subject === "split" && core) {
          hash(0,0,.64,ink);
        } else if (subject === "split") {
          ellipse(0,0,28,28,blue);
          ellipse(0,0,19,19,ice);
          ellipse(0,0,10,10,ink);
        } else if (a > 55) {
          box(-a*.37,-a*.37,a*.74,a*.74,4,null,ink+"55");
          box(-a*.15,-a*.15,a*.3,a*.3,3,core ? white : blue);
        }
        ctx.restore();
        if (a > 40) {
          for (let i = 0; i < 5; i++) {
            const u = a * (.12 + i * .09);
            line([[u,half-u*.49+b*.66],[u,half-u*.49+b*.83]],i === 0 ? accent : edge,3);
          }
        }
      });
    };
    const hash = (x, y, scale, color) => at(x,y,0, () => {
      ctx.scale(scale,scale);
      for (const offset of [-23, 23]) {
        line([[-51,offset],[51,offset]],color,15);
        line([[offset+9,-53],[offset-9,53]],color,15);
      }
    });
    ctx.save();
    ctx.beginPath(); ctx.rect(0,top,width,bottom-top); ctx.clip();
    ctx.translate(width/2,(top+bottom)/2);
    const scale = Math.min(1.3, (bottom - top) / 470);
    ctx.scale(scale, scale);
    ctx.lineJoin = "round"; ctx.lineCap = "round";
    ctx.save();
    ctx.scale(1,.57);
    const halo = ctx.createRadialGradient(0,0,0,0,0,390);
    halo.addColorStop(0,dark ? "#178aff90" : "#63adff80");
    halo.addColorStop(1,"#70c9ff00");
    ctx.fillStyle = halo; ctx.fillRect(-400,-400,800,800);
    ctx.restore();
    // Construction lines and register marks give the set a common scale.
    for (const s of [-1,1]) {
      line([[-740,177*s],[740,-177*s]],guide,1.4);
      for (const t of [-1,1]) {
        const x = 365*s, y = 132*t;
        line([[x-8,y],[x+8,y]],edge);
        line([[x,y-8],[x,y+8]],edge);
      }
    }
    ellipse(0,0,374,177,null,guide,1.5);
    ctx.setLineDash([3,10]); ellipse(0,0,388,187,null,guide,2); ctx.setLineDash([]);
    ellipse(0,166,196,25,shadow);

    function document(lens) {
      at(lens ? -56 : -16, 0, -.2, () => {
        box(-136,-166,278,347,20,shade(-90,-130,100,170,blue,ink),edge);
        box(-145,-176,280,347,20,shade(-130,-130,130,160,white,"#cde2ff","#6da7ff"),white,3);
        box(-119,-146,54,40,6,blue);
        for (let i = 0; i < 3; i++) {
          line([[-45,-144+i*17],[i === 2 ? 39 : 100,-144+i*17]],blue,6);
        }
        line([[-118,-78],[105,-78]],blue,2);
        for (let i = 0; i < 6; i++) {
          const y = -52 + i * 20;
          line([[-116,y],[i % 3 === 2 ? -50 : 9,y]],ink,5);
          line([[65,y],[106,y]],blue,5);
        }
        for (let i = 0; i < 36; i++) {
          box(-117+i*6,86,1+(i*17)%5,46,0,ink);
        }
      });
      at(91,9,.17, () => {
        if (lens) {
          at(79,64,-.64, () => {
            box(-14,-12,28,60,7,ink,ice);
            box(-26,15,52,117,23,shade(-26,0,26,0,ink,blue,"#6ab7ff",blue,ink),ice);
            box(-26,30,52,13,3,accent);
          });
        }
        ellipse(0,13,130,130,ink,edge,3);
        ellipse(0,0,130,130,shade(-80,-80,90,115,white,blue,ink,blue),ice,3);
        ellipse(0,0,114,114,shade(-115,-90,74,100,blue,ink,"#0349c8"),accent,5);
        ellipse(0,0,103,103,null,edge+"77",2);
        if (lens) hash(0,0,1.06,white);
        else line([[-52,3],[-15,37],[55,-38]],hot,18);
        ctx.beginPath(); ctx.arc(0,0,121,Math.PI*1.11,Math.PI*1.54); paint(null,white,5);
      });
    }

    function layers() {
      for (const y of [85,0,-85]) {
        at(0,y,0, () => {
          ctx.transform(1,.47,-1,.47,0,0);
          const base = y === 85;
          box(-104,-104,242,242,16,ink,edge);
          box(-121,-121,242,242,16,shade(-110,-92,105,103,base ? blue : "#7ebbff",blue,"#052888"),ice,3);
          box(-108,-108,216,216,12,null,edge,2);
          for (let i = 0; i < 12; i++) {
            const u = -62 + i * 11;
            line([[u,96],[u,119]],i % 3 ? ice : accent,4);
            line([[96,u],[119,u]],edge,4);
          }
          if (y === -85) {
            box(-78,-78,156,156,9,shade(-52,-76,65,78,ice,accent),white);
            hash(0,0,.8,ink);
            for (const x of [-93,93]) for (const v of [-93,93]) ellipse(x,v,5,5,white);
          }
        });
      }
    }

    function server() {
      for (const y of [66,-23,-112]) {
        const metal = shade(-183,0,183,0,ink,blue,"#62adff",blue,"#07267c",ink,"#2057ef");
        ellipse(0,y+75,183,66,metal,ice);
        box(-183,y,366,75,0,metal);
        for (const x of [-183,183]) line([[x,y],[x,y+75]],ice);
        ellipse(0,y,183,66,shade(-130,y-41,142,y+67,white,"#72b5ff",blue),white,3);
        ellipse(0,y,141,50,null,blue);
        ellipse(0,y,77,27,ink,ice);
        ellipse(0,y,50,16,accent);
        for (let i = 0; i < 3; i++) ellipse(89+i*18,y+91-i*5,4,6,i === 0 ? white : accent);
      }
    }

    function lock() {
      at(0,-5,-.14, () => {
        for (const [thickness,color] of [[53,ink],[45,edge],[30,blue],[13,ice]]) {
          ctx.beginPath(); ctx.arc(0,-68,100,Math.PI,Math.PI*2);
          ctx.lineTo(100,48); ctx.lineTo(-100,48); ctx.lineTo(-100,-68);
          paint(null,color,thickness);
        }
        box(-157,-40,340,230,38,ink,edge,3);
        box(-170,-53,340,230,38,shade(-154,-38,133,130,white,"#72bfff",blue),white,3);
        box(-153,-36,306,196,26,null,ice,3);
        ellipse(0,62,80,80,ink,ice);
        ellipse(0,45,28,28,accent);
        line([[-10,54],[-22,106],[22,106],[10,54]],null,0,accent);
      });
    }

    function circuits() {
      const tree = subject === "tree";
      const pins = tree ? [[-253,94],[-85,94],[85,94],[253,94]] :
        subject === "split" ? [[-261,30],[261,30]] :
          [[-170,-100],[170,-100],[-280,31],[280,31],[-151,135],[151,135]];
      const root = tree ? -147 : -46;
      const trace = points => {
        line(points,ink,12); line(points,accent,5);
      };
      pins.forEach(([x,y]) => {
        const mid = Math.sign(x) * 167;
        trace(tree ? [[0,-78],[mid,-16],[x,y+32]] : [[0,22],[x,y+32]]);
      });
      if (tree) for (const x of [-167,167]) chip(x,-53,46,44);
      for (const [x,y] of pins) chip(x,y,subject === "split" ? 79 : 48,52);
      chip(0,root,tree ? 80 : 118,86,true);
    }

    if (subject === "lens" || subject === "receipt") document(subject === "lens");
    else if (subject === "layers") layers();
    else if (subject === "server") server();
    else if (subject === "key") lock();
    else circuits();
    ctx.restore();
  }

  // Only the final credit in the saved caption can sign a slide. A current profile or
  // an unsigned feed's editorial name must never add a signature to an older export.
  function savedCredit(piece, campaign, byline, attribution) {
    const blocks = (piece.text || "").trimEnd().split(/\r?\n\r?\n/);
    const line = blocks.length > 1 ? blocks.at(-1).split(/\r?\n/, 1)[0] : "";
    const author = (byline?.contributor_id ?? campaign.contributor_id) && byline?.name;
    const prefix = author && author + " · ";
    if (prefix && line.startsWith(prefix) && line.length > prefix.length) {
      return { text: line, author, project: line.slice(prefix.length) };
    }
    const project = line === "Syscoin education · AI-assisted" || line === disclosure
      ? line : attribution || campaign.attribution || disclosure;
    return { text: project, project };
  }

  // Keep the full credit legible on a 4:5 card. Wide pen names get a separate line,
  // reserving space above the footer for both source labels and the illustration.
  function creditLayout(ctx, credit) {
    if (!credit.author) return [];
    function fit(text, start, minimum) {
      for (let size = start; size >= minimum; size--) {
        type(ctx, size, 600, sans, -.01);
        if (ctx.measureText(text).width <= column) return size;
      }
      return 0;
    }
    const size = fit(credit.text, 35, 28);
    if (size) return [{ text: credit.text, size }];
    return [{ text: credit.author, size: fit(credit.author, 34, 22) || 22 },
      { text: credit.project, size: fit(credit.project, 28, 22) || 22 }];
  }

  function render(slide, subject, i, count, logos, credit, frame) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d", {alpha: false, willReadFrequently: true});
    const dark = i % 2 === 0;
    const foreground = dark ? white : ink;
    const subtle = dark ? "#cde8ff" : "#264b88";
    const primary = logos.zk ? "#ff963c" : dark ? "#78f5ff" : blue;
    const background = ctx.createLinearGradient(0,0,width,height);
    background.addColorStop(0, dark ? (i % 4 === 0 ? "#0b43ea" : "#082973") : "#f5faff");
    background.addColorStop(1, dark ? "#041747" : "#d2e3ff");
    ctx.fillStyle = background; ctx.fillRect(0,0,width,height);

    const footer = creditLayout(ctx, credit);
    const extra = footer.length ? 64 + (footer.length - 1) * 42 : 0;
    ctx.fillStyle = white;
    ctx.beginPath(); ctx.arc(margin+29,76,35,0,Math.PI*2); ctx.fill();
    ctx.drawImage(logos.sys,margin-8,39,74,74);
    if (logos.zk) ctx.drawImage(logos.zk,768,34,84,84);
    ctx.fillStyle = foreground;
    if (!footer.length) {
      type(ctx, 31, 600, sans, -.01);
      ctx.fillText(credit.project,151,87,logos.zk ? 598 : 695);
    }
    ctx.textAlign = "right";
    type(ctx, 31, 500, mono);
    ctx.fillText(twoDigits(i+1)+" / "+twoDigits(count),width-margin,87);
    ctx.textAlign = "left";
    const left = footer.length ? 164 : margin;
    const right = footer.length ? (logos.zk ? 740 : 850) : width - margin;
    const segment = (right - left + 10) / count;
    for (let n = 0; n < count; n++) {
      ctx.fillStyle = n === i ? primary : foreground + "40";
      ctx.fillRect(left+segment*n,footer.length ? 74 : 134,segment-10,5);
    }

    const heading = paragraph(ctx,slide.title,true);
    const body = paragraph(ctx,slide.body,false);
    const headingTop = footer.length ? 146 : 182;
    const bodyTop = 1173 - extra - body.height;
    heading.draw(headingTop,foreground);
    const top = headingTop + 13 + heading.height, bottom = bodyTop - 17;
    if (frame) miningArt(ctx,frame,top,bottom,dark,logos.sys);
    else illustrate(ctx,subject,top,bottom,dark,!!logos.zk);
    body.draw(bodyTop,foreground);

    ctx.fillStyle = foreground + "55";
    ctx.fillRect(margin,1200-extra,column,2);
    const y = (slide.sources.length === 1 ? 1270 : 1252) - extra;
    type(ctx,25,600,mono,.03);
    ctx.fillStyle = subtle;
    ctx.fillText(slide.sources.length === 1 ? "SOURCE" : "SOURCES",margin,y);
    ctx.fillStyle = foreground;
    slide.sources.forEach(({title}, n) => {
      type(ctx,29,500,sans,-.01);
      if (ctx.measureText(title).width > column-145) type(ctx,26,500,sans,-.01);
      ctx.fillText(sourceLabel(ctx,title,column-145),margin+145,y+38*n,column-145);
    });
    footer.forEach(({ text, size }, index) => {
      type(ctx, size, 600, sans, -.01);
      ctx.fillStyle = index ? subtle : foreground;
      ctx.fillText(text, margin, 1284 - 42 * (footer.length - 1 - index), column);
    });
    return canvas;
  }

  // PNG data is already compressed. Store it unchanged in a single ZIP32
  // download so the browser never needs multiple-download permission.
  const crcTable = Uint32Array.from({length:256}, (_, value) => {
    for (let i = 0; i < 8; i++) value = (value >>> 1) ^ (value & 1 ? 0xedb88320 : 0);
    return value;
  });
  function zip(files) {
    const entries = [], directory = [];
    let offset = 0, directoryLength = 0;
    for (const [filename, data] of files) {
      const name = new TextEncoder().encode(filename);
      let crc = 0xffffffff;
      for (const byte of data) crc = crcTable[(crc ^ byte) & 255] ^ (crc >>> 8);
      const local = new DataView(new ArrayBuffer(30));
      local.setUint32(0,0x04034b50,true);
      local.setUint16(4,20,true);
      local.setUint16(12,33,true); // DOS minimum date, 1980-01-01
      local.setUint32(14,~crc,true);
      local.setUint32(18,data.length,true);
      local.setUint32(22,data.length,true);
      local.setUint16(26,name.length,true);
      entries.push(local,name,data);
      const central = new DataView(new ArrayBuffer(46));
      central.setUint32(0,0x02014b50,true);
      central.setUint16(4,20,true);
      new Uint8Array(central.buffer,6,26).set(new Uint8Array(local.buffer,4));
      central.setUint32(42,offset,true);
      directory.push(central,name);
      directoryLength += central.byteLength + name.length;
      offset += local.byteLength + name.length + data.length;
    }
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0,0x06054b50,true);
    end.setUint16(8,files.length,true);
    end.setUint16(10,files.length,true);
    end.setUint32(12,directoryLength,true);
    end.setUint32(16,offset,true);
    return new Blob([...entries,...directory,end],{type:"application/zip"});
  }

  function png(canvas) {
    return new Promise((resolve,reject) => canvas.toBlob(blob => {
      if (blob) resolve(blob);
      else reject(Error("The browser could not create this PNG."));
    }, "image/png"));
  }

  async function archive(pages, caption) {
    const files = await Promise.all(pages.map(async (page, index) => {
      const blob = await png(page);
      return [twoDigits(index+1)+".png",new Uint8Array(await blob.arrayBuffer())];
    }));
    files.push(["caption.txt",new TextEncoder().encode(caption)]);
    return zip(files);
  }

  function node(tag, className, text = "") {
    const item = document.createElement(tag);
    item.className = className;
    item.textContent = text;
    return item;
  }

  function button(className, text, label) {
    const item = node("button",className,text);
    item.type = "button";
    if (label) item.setAttribute("aria-label",label);
    return item;
  }

  function resolveSlides(piece, campaign) {
    const catalog = new Map(campaign.sources.map(s => [s.id,s]));
    const evidence = new Map(campaign.evidence.map(e => [e.id,catalog.get(e.source_id)]));
    return piece.slides.map(slide => {
      const sources = [...new Set(slide.evidence_ids.map(id => evidence.get(id)))];
      if (!sources.length || sources.length > 2 || sources.some(s => !s?.title)) {
        throw Error("A slide needs a matching source before the carousel is available.");
      }
      return {...slide,sources};
    });
  }

  function mount(container, piece, {campaign, canExport, verifyExport, attribution, byline}) {
    const root = node("section","media-art");
    root.setAttribute("aria-label","Instagram carousel");
    const status = node("p","ma-status","Preparing the carousel…");
    status.setAttribute("role","status");
    root.append(status);
    container.replaceChildren(root);
    const active = () => root.isConnected && root.parentNode === container;
    const approved = () => canExport === true && piece.status === "approved" &&
      !["blocked","cancelled"].includes(campaign.status);

    async function prepare() {
      const slides = resolveSlides(piece,campaign);
      const zkTopic = /zksys/i.test(piece.title);
      const usesZk = slides.map(s => zkTopic || /zksys/i.test(s.title+" "+s.body));
      const [sys, zk] = await Promise.all([mark("/syscoin-mark.svg"),usesZk.some(Boolean) ? mark("/zksys-mark.svg") : null]);
      if (!active()) return;
      const subjects = slideArt(slides), frames = miningFrames(slides);
      const credit = savedCredit(piece, campaign, byline || campaign.bylines?.instagram, attribution);
      const pages = slides.map((s,i) => render(s,subjects[i],i,slides.length,{sys,zk: usesZk[i] && zk},credit,frames[i]));
      const layout = node("div","ma-layout");
      const preview = node("div","ma-preview");
      const panel = node("div","ma-panel");
      const title = node("h3","ma-title","Instagram carousel");
      const details = node("p","ma-meta",slides.length+" slides · 1080 × 1350 px");
      const thumbs = node("div","ma-thumbs");
      const navigation = node("div","ma-nav");
      const prev = button("ma-arrow","←","Previous slide");
      const next = button("ma-arrow","→","Next slide");
      const number = node("span","ma-count");
      number.setAttribute("aria-live","polite");
      navigation.append(prev,number,next);
      const sources = node("div","ma-sources");
      const actions = node("div","ma-actions");
      const all = button("ma-zip","Download ZIP","Download all slides and the caption as a ZIP");
      const single = button("ma-png","Save PNG","Download current slide as a PNG");
      actions.append(all,single);
      panel.append(title,details,thumbs,navigation,sources,actions,status);
      layout.append(preview,panel);
      root.replaceChildren(layout);

      let current = 0;
      function show(index) {
        current = (index + pages.length) % pages.length;
        const slide = slides[current];
        preview.replaceChildren(pages[current]);
        pages[current].setAttribute("role","img");
        pages[current].setAttribute("aria-label",[slide.title,slide.body,frames[current]?.description,credit.text]
          .filter(Boolean).join(" — "));
        number.textContent = "Slide "+(current+1)+" of "+pages.length;
        Array.from(thumbs.children).forEach((thumb,i) => {
          thumb.setAttribute("aria-pressed",String(i === current));
        });
        sources.replaceChildren(node("p","ma-label",slide.sources.length > 1 ? "Sources" : "Source"));
        for (const source of slide.sources) sources.append(node("p","ma-source",source.title));
      }
      pages.forEach((page,i) => {
        const thumb = button("ma-thumb","","Slide "+(i+1)+" — "+slides[i].title);
        const small = node("canvas","ma-small");
        small.width = 176; small.height = 220;
        small.getContext("2d").drawImage(page,0,0,176,220);
        thumb.append(small);
        thumb.onclick = () => show(i);
        thumbs.append(thumb);
      });
      prev.onclick = () => show(current-1);
      next.onclick = () => show(current+1);
      layout.onkeydown = event => {
        if (!["ArrowLeft","ArrowRight"].includes(event.key)) return;
        event.preventDefault();
        show(current + (event.key === "ArrowLeft" ? -1 : 1));
        if (thumbs.contains(event.target)) thumbs.children[current].focus();
      };
      let touch;
      preview.ontouchstart = event => { touch = event.touches[0]; };
      preview.ontouchend = event => {
        if (!touch || !event.changedTouches.length) return;
        const end = event.changedTouches[0];
        const dx = end.clientX - touch.clientX;
        if (Math.abs(dx) > Math.max(40,Math.abs(end.clientY-touch.clientY))) show(current + (dx < 0 ? 1 : -1));
        touch = null;
      };
      show(0);
      all.disabled = single.disabled = !approved();
      status.textContent = approved() ? "ZIP includes numbered PNGs and caption.txt." :
        piece.status === "approved" ? "Refresh the desk to check this draft before downloading." :
        "Approve this draft to download the slides.";

      async function download(bundle) {
        if (!approved() || !active() || all.disabled) return;
        all.disabled = single.disabled = true;
        const index = current;
        try {
          status.textContent = "Preparing download…";
          const file = bundle ? await archive(pages,piece.text) : await png(pages[index]);
          if (!active()) return;
          if (!approved() || (verifyExport && !(await verifyExport()))) {
            status.textContent = "Couldn’t confirm approval. Refresh the draft before downloading.";
            return;
          }
          if (!active()) return;
          const link = node("a","ma-download");
          link.download = bundle ? "syscoin-carousel.zip" : "syscoin-slide-"+twoDigits(index+1)+".png";
          link.href = URL.createObjectURL(file);
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href),30000);
          status.textContent = bundle ? "ZIP includes numbered PNGs and caption.txt." : "Saved slide "+(index+1)+" as a PNG.";
        } catch {
          status.textContent = "Download unavailable. Refresh the draft and try again.";
        } finally {
          all.disabled = single.disabled = !approved();
        }
      }
      all.onclick = () => download(true);
      single.onclick = () => download(false);
    }
    prepare().catch(error => {
      if (active()) root.replaceChildren(node("p","ma-status",error.message || "Carousel unavailable."));
    });
    return () => root.remove();
  }

  window.StudioMediaArt = {mount};
})();
