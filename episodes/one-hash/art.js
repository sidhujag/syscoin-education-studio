"use strict";
(() => {
  const canvas = document.querySelector("#field");
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    window.proofArt = { draw() {} };
    return;
  }
  const gold = "#faba76", aqua = "#8de3d6", pale = "#d5dcc9", dim = "#889485";
  const tau = Math.PI * 2;
  function line(points, color, width = 1, alpha = 1) {
    ctx.save(); ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = width; ctx.globalAlpha = alpha;
    points.forEach(([x,y],i) => i ? ctx.lineTo(x,y) : ctx.moveTo(x,y)); ctx.stroke(); ctx.restore();
  }
  function dot(x,y,r,color,alpha = 1) {
    ctx.save();ctx.fillStyle=color;ctx.globalAlpha=alpha;ctx.beginPath();ctx.arc(x,y,r,0,tau);ctx.fill();ctx.restore();
  }
  function text(s,x,y,color=dim,size=11,align="left") {
    ctx.save();ctx.font=size+'px "SFMono-Regular", Consolas, monospace';ctx.textAlign=align;ctx.fillStyle=color;ctx.fillText(s,x,y);ctx.restore();
  }
  function path(n,fn) {return Array.from({length:n+1},(_,i)=>fn(i/n));}
  function light(x,y,r,color) {
    const glow=ctx.createRadialGradient(x,y,0,x,y,r);glow.addColorStop(0,color);glow.addColorStop(1,"transparent");
    ctx.fillStyle=glow;ctx.fillRect(x-r,y-r,r*2,r*2);
  }
  function orbit(x,y,rx,ry,angle,t){
    const a=rx*Math.cos(t),b=ry*Math.sin(t);return [x+a*Math.cos(angle)-b*Math.sin(angle),y+a*Math.sin(angle)+b*Math.cos(angle)];
  }
  function substrate() {
    for(let x=10;x<620;x+=18) for(let y=10;y<385;y+=18) dot(x,y,.65,"#a6b8a0",.22);
    [[12,14],[618,14],[12,376],[618,376]].forEach(([x,y])=>{line([[x-4,y],[x+4,y]],dim,1,.42);line([[x,y-4],[x,y+4]],dim,1,.42);});
  }
  // Project each torus into the plane. Depth controls the visibility of every segment.
  function torus(x,y,flip,color,t) {
    function project(u,v) {
      const ring=105+26*Math.cos(v);
      const X=ring*Math.cos(u),Y=ring*Math.sin(u),Z=26*Math.sin(v);
      const a=.94+flip*.1+.065*Math.sin(t*.19),b=flip*.65;
      const y1=Y*Math.cos(a)-Z*Math.sin(a),z1=Y*Math.sin(a)+Z*Math.cos(a);
      const x1=X*Math.cos(b)-y1*Math.sin(b),yy=X*Math.sin(b)+y1*Math.cos(b);
      return [x+x1*1.11,y+yy*1.11,z1];
    }
    for(let k=0;k<38;k++) {
      const u=k*tau/38+t*.035;
      for(let j=0;j<19;j++){
        const p=project(u,j*tau/19),q=project(u,(j+1)*tau/19);
        line([p,q],color,1.05,.2+.65*((p[2]+140)/280));
      }
    }
    for(let j=0;j<13;j++){
      const v=j*tau/13;
      for(let k=0;k<65;k++){
        const p=project(k*tau/65,v),q=project((k+1)*tau/65,v);
        line([p,q],color,j===0?1.55:.74,.13+.65*((p[2]+140)/280));
      }
    }
    for(let j=0;j<3;j++){const p=project(t*.4+j*2.09,0);light(p[0],p[1],8,color+"62");dot(p[0],p[1],2.4,color);}
  }
  function opening(t) {
    light(245,201,153,"#c7894630");light(411,208,158,"#6ba59429");
    for(let i=0;i<6;i++) line(path(160,h=>orbit(322,200,258+i*6,129+i*4,-.18,h*tau)),"#9aab91",.8,.09);
    torus(248,169,-1,gold,t);torus(384,218,1,aqua,t);
    line([[117,57],[160,57],[193,90]],gold,.85,.75);text("BITCOIN PARENT",116,49,gold,12);
    line([[439,281],[476,318],[536,318]],aqua,.85,.75);text("SYSCOIN",539,336,aqua,12,"right");
    text("SHA-256d",49,331,pale,12);line([[49,341],[107,341]],dim,.8,.55);
  }
  const proofNodes=[[80,269],[235,173],[404,211],[542,94]];
  function proof(step,t){
    light(proofNodes[step][0],proofNodes[step][1],90,"#9ab3a32b");
    const names=[["SYSCOIN","HEADER HASH"],["AUXILIARY","MERKLE ROOT"],["PARENT","COINBASE"],["PARENT","HEADER"]];
    for(let i=0;i<3;i++) {
      const a=proofNodes[i],b=proofNodes[i+1];
      const pts=path(75,k=>[a[0]+(b[0]-a[0])*k,a[1]+(b[1]-a[1])*(.5-.5*Math.cos(k*Math.PI))]);
      line(pts, i<step?aqua:"#71806e",i<step?2.2:1.2);
      if(i!==1) for(let j=1;j<=3;j++){const pos=pts[17*j];line([[pos[0]-13,pos[1]-35],[pos[0],pos[1]]],dim,1,.65);dot(pos[0]-13,pos[1]-35,2.5,dim);}
      if(i<step||step===0&&i===0){const pos=pts[Math.floor(((t*.32+i*.22)%1)*74)];dot(pos[0],pos[1],3,aqua);}
    }
    proofNodes.forEach(([x,y],i)=>{
      const active=i===step,c=i===3?gold:aqua;
      for(let j=0;j<(active?8:4);j++)line(path(65,k=>orbit(x,y,18+j*2.3,11+j*1.45,-.34,k*tau)),c,1.1,active?.9-j*.08:.4-j*.06);
      dot(x,y,active?4:2,c);text(names[i][0],x,y+49,active?pale:dim,12,"center");text(names[i][1],x,y+65,active?pale:dim,12,"center");
    });
    text("AUXILIARY BRANCH",138,126,dim,10,"center");text("PARENT BRANCH",449,65,dim,10,"center");
  }
  function targets(hash,t) {
    const left=77,right=564,scale=n=>left+(right-left)*n/255;
    text("ILLUSTRATIVE 8-BIT SCALE",left,51,dim,12);text("H = "+hash,right,51,pale,15,"right");
    [0,32,64,96,128,160,192,224,255].forEach(n=>{const x=scale(n);line([[x,89],[x,306]],dim,1,.16);text(String(n),x,329,dim,10,"center");});
    [[24,143,gold,"BITCOIN"],[112,251,aqua,"SYSCOIN"]].forEach(([target,y,color,label])=>{
      const limit=scale(target),hx=scale(hash);
      text(label+" TARGET ≤ "+target,left,y-22,color,13);
      line([[left,y],[right,y]],dim,1,.62);
      for(let j=-5;j<=5;j++)line([[left,y+j],[limit,y+j]],color,1,1-Math.abs(j)*.12);
      line([[limit,y-11],[limit,y+11]],color,2);
      light(hx,y,13,hash<=target?color+"88":"#c0c6b24a");dot(hx,y,4.9,hash<=target?color:pale);
      text(hash<=target?"PASSES":"MISSES",right,y-22,hash<=target?color:pale,13,"right");
    });
    const hx=scale(hash);
    ctx.save();ctx.setLineDash([4,5]);line([[hx,77],[hx,307]],pale,1.2,.9);ctx.restore();
    dot(hx,80,3,pale);text("SAME PARENT HASH",left,365,dim,11);
  }
  function ledger(t,answer) {
    const top=[[63,149],[160,139],[264,146],[365,120],[469,134],[565,115]],bottom=[[60,266],[173,258],[282,275],[387,257],[490,269],[568,249]];
    function chain(nodes,color){line(nodes,color,1.7,.8);nodes.forEach(([x,y],i)=>{const r=14;
      line([[x,y-r],[x+r,y-r*.45],[x+r,y+r*.45],[x,y+r],[x-r,y+r*.45],[x-r,y-r*.45],[x,y-r]],color,1.2,.9);
      line([[x-r,y-r*.45],[x,y+1],[x+r,y-r*.45]],color,.9,.9);line([[x,y+1],[x,y+r]],color,.9,.9);
      if(i===3){light(x,y,20,color+"40");dot(x,y,2.4,color);}
    });}
    text("BITCOIN ACTIVE CHAIN",64,77,gold,14);text("SYSCOIN CANDIDATE HISTORY",64,324,aqua,14);
    chain(top,gold);chain(bottom,aqua);const a=bottom[3],b=top[3];
    ctx.save();ctx.setLineDash([4,6]);line([a,b],pale,1.2,.7);ctx.restore();
    if(answer===1){const k=(t*.4)%1;dot(a[0]+(b[0]-a[0])*k,a[1]+(b[1]-a[1])*k,4,pale);text("HASH MATCH",408,193,pale,11);}
  }
  function draw(chapter,step,hash,answer,time) {
    const rect=canvas.getBoundingClientRect(),scale=Math.min(window.devicePixelRatio||1,2);
    const w=Math.round(rect.width*scale),h=Math.round(rect.height*scale);
    if(w<=0||h<=0)return;
    if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
    ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,w,h);
    const fit=Math.min(w/630,h/390);
    ctx.setTransform(fit,0,0,fit,(w-630*fit)/2,(h-390*fit)/2);substrate();
    if(chapter===0)opening(time);
    else if(chapter===1)proof(step,time);
    else if(chapter===2)targets(hash,time);
    else ledger(time,answer);
  }
  window.proofArt = { draw };
})();
