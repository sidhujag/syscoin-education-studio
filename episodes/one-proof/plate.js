"use strict";
// Draw one etched sheet in several views. All coordinates and phases depend only on the requested film time.
window.drawProofPlate = (() => {
  const acid="#cfe78c", violet="#afa6ff", copper="#ffa678", pale="#e3e7df", quiet="#a9b4bd", edge="#52616e";
  const height=456, width=672, tau=Math.PI*2;
  const clamp=(x,a=0,b=1)=>Math.max(a,Math.min(b,x));
  const lerp=(a,b,p)=>a+(b-a)*p;
  function path(ctx,points,stroke,weight=1,fill=null) {
    ctx.beginPath();ctx.moveTo(...points[0]);
    for(const point of points.slice(1))ctx.lineTo(...point);
    if(fill){ctx.closePath();ctx.fillStyle=fill;ctx.fill();}
    if(stroke){ctx.strokeStyle=stroke;ctx.lineWidth=weight;ctx.stroke();}
  }
  function dot(ctx,x,y,r,color) {
    ctx.fillStyle=color;ctx.beginPath();ctx.arc(x,y,r,0,tau);ctx.fill();
  }
  function note(ctx,label,x,y,align="left",color=quiet,size=17) {
    const gain=ctx.canvas.clientWidth<460?1.09:1;
    ctx.font="500 "+Math.round(size*gain)+"px ui-monospace, Menlo, Consolas, monospace";
    ctx.fillStyle=color;ctx.textAlign=align;ctx.textBaseline="middle";ctx.fillText(label,x,y);
  }
  function pointOn(points,p) {
    const lengths=points.slice(1).map((b,i)=>Math.hypot(b[0]-points[i][0],b[1]-points[i][1]));
    let d=clamp(p)*lengths.reduce((sum,length)=>sum+length,0);
    for(let i=0;i<lengths.length;i++){
      if(d<=lengths[i])return [lerp(points[i][0],points[i+1][0],d/lengths[i]),lerp(points[i][1],points[i+1][1],d/lengths[i])];
      d-=lengths[i];
    }
    return points.at(-1);
  }
  function signal(ctx,points,phase,color) {
    path(ctx,points,"#222c35",9);path(ctx,points,color,2);
    const [x,y]=pointOn(points,phase);
    ctx.save();ctx.shadowBlur=15;ctx.shadowColor=color;dot(ctx,x,y,5,color);ctx.restore();
  }
  function sheet(ctx,x,y,w,h,skew,face,trim=violet,etch=true) {
    const A=[x,y],B=[x+w,y-skew],C=[x+w,y+h-skew],D=[x,y+h], off=7;
    path(ctx,[D,C,[C[0]+off,C[1]-5],[D[0]+off,D[1]-5]],null,0,"#111923");
    path(ctx,[B,[B[0]+off,B[1]-5],[C[0]+off,C[1]-5],C],trim,.7,"#26303e");
    path(ctx,[A,B,C,D],trim,1.4,face);
    if(etch){
      ctx.save();ctx.globalAlpha=.43;
      for(let pos=9;pos<h-3;pos+=5.2)path(ctx,[[x+3,y+pos],[x+w-1,y+pos-skew]],trim,.65);
      ctx.restore();
    }
    return [A,B,C,D];
  }
  function loom(ctx,time,ending) {
    const strips=155,col=[];
    function pt(theta,v){
      const phase=time*.048, tw=theta*.5+.58*Math.sin(theta+.26)+.34+phase;
      const rad=168+v*Math.cos(tw),a=theta+.20*Math.sin(phase);
      const x=rad*Math.cos(a), y=rad*Math.sin(a),z=v*Math.sin(tw)+15*Math.sin(theta*2+.32);
      const rz=x*.93-y*.35, ry=x*.35+y*.93;
      return [339+rz*1.22,219+(.52*ry-.86*z)*1.39,.86*ry+.52*z];
    }
    for(let i=0;i<strips;i++){
      const a=i*tau/strips,b=(i+1)*tau/strips,p=pt((a+b)/2,0);
      col.push({a,b,z:p[2]});
    }
    col.sort((l,r)=>l.z-r.z);
    for(const {a,b,z} of col){
      const l=pt(a,-49),r=pt(a,49),l2=pt(b,-49),r2=pt(b,49);
      const light=clamp((z+180)/370), shine=Math.pow(.5+.5*Math.cos(a*1.72+.37+time*.04),3);
      const hue=ending?lerp(73,238,1-shine):lerp(248,75,shine);
      const tone="hsl("+hue+" 38% "+(23+light*23+shine*12)+"%)";
      path(ctx,[l.slice(0,2),r.slice(0,2),r2.slice(0,2),l2.slice(0,2)],tone,1,tone);
      ctx.globalAlpha=.32+shine*.4;
      path(ctx,[l.slice(0,2),r.slice(0,2)],pale,.7);
      ctx.globalAlpha=1;
      for(const v of [-49,-38,-22,0,21,36,49]){
        const p=pt(a,v),q=pt(b,v);
        path(ctx,[p.slice(0,2),q.slice(0,2)],Math.abs(v)===49?pale:"#9097a2",Math.abs(v)===49?1.15:.55);
      }
    }

  }
  function headerPlate(ctx,p) {
    const unpack=1-Math.exp(-p*.64),drop=3+unpack*(6+2*Math.sin(p*.42)),x=87,y=145,w=455,h=112,s=59;
    for(let layer=4;layer>=1;layer--)sheet(ctx,x+layer*7,y+layer*drop,w,h,s,"#1d2234",layer===1?violet:"#455065",false);
    sheet(ctx,x,y,w,h,s,"#35374c",violet);
    const parts=[4,32,32,4,4,4];let offset=0;
    parts.forEach((bytes,i)=>{
      const start=offset/80,end=(offset+bytes)/80;
      if(i===2)path(ctx,[[x+w*start,y-s*start],[x+w*end,y-s*end],[x+w*end,y+h-s*end],[x+w*start,y+h-s*start]],acid,1,"#545f39");
      path(ctx,[[x+w*end,y-s*end],[x+w*end,y+h-s*end]],i===2?acid:pale,1.2);
      offset+=bytes;
    });
    const mid=.65;
    path(ctx,[[x+w*mid,y-s*mid],[x+w*mid-18,65],[x+w*mid+28,65]],acid,1.5);
    note(ctx,"Merkle root",x+w*mid+34,64,"left",acid,18);
    path(ctx,[[x+30,y+h+drop*4+4],[x+30,326],[x+92,326]],edge,1.3);
    note(ctx,"80-byte parent header",x+102,326,"left",pale,18);
    for(let i=0;i<=80;i++)path(ctx,[[97+i*5.9,373],[97+i*5.9,373+(i%8===0?9:4)]],i%8===0?quiet:edge,.75);
  }
  function branchPlate(ctx,p,parent){
    const color=parent?violet:acid;
    const points=[[96,262],[171,255],[231,205],[327,205],[397,145],[495,145]];
    const other=[[[96,201],[171,201],[231,205]],[[185,120],[254,120],[327,205]],[[326,83],[361,83],[397,145]]];
    // Both paths meet at the coinbase on the right. The second traces back from that joint.
    const mirror=x=>parent?width-x:x;
    ctx.save();if(parent){ctx.translate(width,0);ctx.scale(-1,1);}
    other.forEach(pts=>{path(ctx,pts,edge,1.4);sheet(ctx,pts[0][0]-18,pts[0][1]-10,29,19,5,"#222b32",edge);});
    const fraction=clamp(.02+p*.34);
    const trace=[];
    for(let i=0;i<=56;i++)trace.push(pointOn(points,fraction*i/56));
    path(ctx,points,edge,1.3);signal(ctx,trace,(.12+p*.085)%1,color);
    sheet(ctx,51,246,59,43,8,parent?"#39354e":"#465238",color);
    sheet(ctx,487,123,117,64,13,parent?"#39354e":"#465238",color);
    ctx.save();ctx.globalAlpha=.7;
    for(let i=0;i<30;i++)path(ctx,[[499+i*3.1,145-i*.31],[499+i*3.1,158-i*.31]],color,i%5===0?2:.7);
    ctx.restore();
    path(ctx,[[83,291],[83,322],[108,322]],color,1);
    path(ctx,[[554,195],[554,232]],color,1);
    ctx.restore();
    const align=parent?"right":"left";
    note(ctx,parent?"Parent coinbase":"Syscoin header",mirror(114),322,align,pale,17);
    note(ctx,parent?"transaction hash":"hash",mirror(114),344,align,quiet,15);
    note(ctx,parent?"Parent header":"Auxiliary root",mirror(554),254,"center",pale,17);
    note(ctx,parent?"Merkle root":"in coinbase input",mirror(554),276,"center",quiet,15);
    note(ctx,"Sibling hashes",mirror(197),75,"center",quiet,14);
  }
  function limits(ctx,p) {
    const left=98,right=590,x=n=>lerp(left,right,n/64),where=14;
    [[52,168,acid,"Syscoin"],[20,286,copper,"Bitcoin"]].forEach(([limit,y,color,name])=>{
      note(ctx,name,left,y-51,"left",color,21);
      path(ctx,[[left,y],[right,y]],edge,1.3);
      sheet(ctx,left,y-13,x(limit)-left,23,0,name==="Syscoin"?"#3b4c34":"#49372f",color,false);
      for(let n=1;n<=Math.floor(limit);n++)path(ctx,[[x(n)-2,y-10],[x(n)+2,y+7]],color,.5);
      path(ctx,[[x(limit),y-26],[x(limit),y+23]],color,2);note(ctx,"limit "+limit,x(limit)+6,y+39,"center",color,16);
    });
    ctx.setLineDash([3,4]);path(ctx,[[x(where),134],[x(where),307]],pale,1.6);ctx.setLineDash([]);
    for(const y of [168,286]){ctx.save();ctx.shadowBlur=4+2*Math.sin(p*.6);ctx.shadowColor=pale;dot(ctx,x(where),y,6,pale);ctx.restore();}
    note(ctx,"Header hash = 14",x(where),76,"center",pale,19);note(ctx,"0",left,370,"center",quiet,14);note(ctx,"64",right,370,"center",quiet,14);
    path(ctx,[[left,353],[right,353]],edge,1);
    for(let n=0;n<=64;n+=2)path(ctx,[[x(n),353],[x(n),353+(n%8===0?7:3)]],edge,1);
  }
  function fork(ctx,p,onChain) {
    const common=[[61,230],[142,230],[222,230]], upper=[[222,230],[300,143],[382,143],[468,143],[558,143]],
      lower=[[222,230],[300,292],[382,292],[468,292]];
    const hot=onChain?lower:upper,cold=onChain?upper:lower;
    path(ctx,common,copper,2.6);path(ctx,cold,edge,1.6);signal(ctx,hot,(p*.13+.48)%1,copper);
    for(const [branch,color] of [[common,copper],[cold,edge],[hot,copper]]){
      branch.forEach(([x,y])=>sheet(ctx,x-13,y-10,27,22,4,color===copper?"#5a3c33":"#25303a",color,false));
    }
    const [x,y]=lower[2];
    ctx.strokeStyle=violet;ctx.lineWidth=2;ctx.beginPath();ctx.ellipse(x,y,25,22,0,0,tau);ctx.stroke();
    path(ctx,[[x,y+23],[x,342],[x+28,342]],violet,1.3);
    note(ctx,"Our parent",x+34,342,"left",violet,17);
    note(ctx,"Active chain",onChain?522:501,onChain?289:101,"center",copper,17);
    note(ctx,onChain?"Confirmations  2":"Confirmations  −1",333,400,"center",pale,20);
  }
  function ballots(ctx,p) {
    for(let i=4;i>=0;i--){
      const x=158+i*22,y=158+i*13+Math.sin(p*.22+i*.3)*3,w=271,h=121,slant=33;
      sheet(ctx,x,y,w,h,slant,i?"#232d34":"#34394c",i?edge:violet,false);
      if(i===0){
        note(ctx,"FINALITY VOTE",x+34,y+27,"left",pale,15);
        const pts=[];
        for(let j=0;j<80;j++){const n=j/79;pts.push([x+28+n*201,y+80-n*21+Math.sin(n*tau*3)*9*Math.sin(n*Math.PI)+Math.sin(n*tau*13)*6]);}
        path(ctx,pts,violet,1.7);
      }
    }
    path(ctx,[[165,150],[137,93],[111,93]],violet,1);
    note(ctx,"Sentry signatures",116,70,"left",violet,19);
    note(ctx,"Post-quantum ChainLocks",335,371,"center",pale,19);
  }
  return (canvas,scene,time,progress,active)=>{
    const size=canvas.getBoundingClientRect(),dpr=Math.min(window.devicePixelRatio||1,2);
    const px=Math.max(1,Math.round(size.width*dpr)),py=Math.max(1,Math.round(size.height*dpr));
    if(canvas.width!==px||canvas.height!==py){canvas.width=px;canvas.height=py;}
    const ctx=canvas.getContext("2d");ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,px,py);
    const scale=Math.min(px/width,py/height);ctx.translate((px-width*scale)/2,(py-height*scale)/2);ctx.scale(scale,scale);
    const fog=ctx.createRadialGradient(330,215,8,330,215,280);fog.addColorStop(0,"rgba(109,115,151,.12)");fog.addColorStop(1,"rgba(60,70,92,0)");
    ctx.fillStyle=fog;ctx.fillRect(0,0,width,height);
    for(let x=32;x<width;x+=23)for(let y=20;y<height;y+=23)dot(ctx,x,y,.74,"#6f788c55");
    if(scene===0||scene===7)loom(ctx,time,scene===7);
    else if(scene===1)headerPlate(ctx,progress);
    else if(scene===2||scene===3)branchPlate(ctx,progress,scene===3);
    else if(scene===4)limits(ctx,progress);
    else if(scene===5)fork(ctx,progress,active);
    else ballots(ctx,progress);
  };
})();
