"use strict";
window.receiptArt=(()=>{
  const mix=(a,b,p)=>a+(b-a)*p, clip=(x,a=0,b=1)=>Math.max(a,Math.min(b,x));
  const smooth=x=>{x=clip(x);return x*x*(3-2*x);};
  let textures=null,width=0,height=0,portrait=false,ctx;
  function random(n){const x=Math.sin(n*127.1+311.7)*43758.5453;return x-Math.floor(x);}
  function lin(x,y,x2,y2,stops){
    const g=ctx.createLinearGradient(x,y,x2,y2);stops.forEach((c,i)=>g.addColorStop(i/(stops.length-1),c));return g;
  }
  function glow(x,y,r,c){const g=ctx.createRadialGradient(x,y,0,x,y,r);g.addColorStop(0,c);g.addColorStop(1,"transparent");ctx.fillStyle=g;ctx.fillRect(x-r,y-r,r*2,r*2);}
  function shape(points,fill,stroke=null,weight=1){ctx.beginPath();ctx.moveTo(...points[0]);points.slice(1).forEach(p=>ctx.lineTo(...p));ctx.closePath();if(fill){ctx.fillStyle=fill;ctx.fill();}if(stroke){ctx.lineWidth=weight;ctx.strokeStyle=stroke;ctx.stroke();}}
  function line(points,color,weight=1){ctx.beginPath();ctx.moveTo(...points[0]);points.slice(1).forEach(p=>ctx.lineTo(...p));ctx.strokeStyle=color;ctx.lineWidth=weight;ctx.stroke();}
  function ellipse(x,y,rx,ry,color,angle=0){ctx.fillStyle=color;ctx.beginPath();ctx.ellipse(x,y,rx,ry,angle,0,Math.PI*2);ctx.fill();}
  function text(s,x,y,size,color,font="mono",align="left"){
    ctx.font=(font==="bold"?"800 ":"500 ")+size+"px "+(font==="mono"?'Menlo,Consolas,monospace':'"Helvetica Neue",Arial,sans-serif');
    ctx.fillStyle=color;ctx.textAlign=align;ctx.textBaseline="alphabetic";ctx.fillText(s,x,y);
  }
  function mapImage(img,A,B,D,y0=0,y1=img.height) {
    const h=y1-y0;
    ctx.save();ctx.transform((B[0]-A[0])/img.width,(B[1]-A[1])/img.width,(D[0]-A[0])/h,(D[1]-A[1])/h,A[0],A[1]);
    ctx.drawImage(img,0,y0,img.width,h,0,0,img.width,h+.6);ctx.restore();
  }
  function ticket(title,rows,mark,theme){
    const c=document.createElement("canvas");c.width=450;c.height=740;const g=c.getContext("2d"),ink=theme||"#302c22";
    g.fillStyle="#eee2c3";g.fillRect(0,0,c.width,c.height);
    for(let i=0;i<5800;i++){g.fillStyle=i%2?"#705a2816":"#fffaf342";g.fillRect(random(i+1)*450,random(6200+i)*740,1+random(i+792)*1.5,1);}
    g.fillStyle=ink;g.font="bold 19px Menlo,monospace";g.fillText("SYSCOIN STUDIO",38,57);
    g.font="16px Menlo,monospace";g.fillText("PRINTED SPECIMEN",38,82);
    g.fillRect(38,101,374,3);g.font="800 46px Arial";g.fillText(title,36,162,379);
    g.strokeStyle=ink;g.setLineDash([6,6]);g.beginPath();g.moveTo(38,189);g.lineTo(412,189);g.stroke();g.setLineDash([]);
    rows.forEach(([k,v],i)=>{const y=230+i*88;g.fillStyle="#6d654e";g.font="18px Menlo,monospace";g.fillText(k,38,y);g.fillStyle=ink;g.font="bold 31px Menlo,monospace";g.fillText(v,38,y+37,365);});
    const markY=545;g.save();g.translate(49,markY);g.rotate(-.035);g.strokeStyle=ink;g.lineWidth=3;g.strokeRect(0,0,349,48);g.fillStyle=ink;g.font="bold 22px Menlo,monospace";g.fillText(mark,11,32,330);g.restore();
    for(let x=40,i=0;x<404;i++){const size=1+Math.floor(random(33+i)*5);g.fillRect(x,640,size,39);x+=size+1+Math.floor(random(i+482)*4);}
    g.font="14px Menlo,monospace";g.fillText("EDUCATIONAL EXAMPLE",39,703);
    for(let j=15;j<735;j+=17){g.fillStyle="#8c775236";g.fillRect(0,j,5,1);g.fillRect(445,j,5,1);}
    return c;
  }
  function materials(f){
    const top=document.createElement("canvas");top.width=490;top.height=275;const g=top.getContext("2d");
    const grad=g.createLinearGradient(0,0,490,275);grad.addColorStop(0,"#627674");grad.addColorStop(.5,"#8caaa4");grad.addColorStop(1,"#d3c99d");g.fillStyle=grad;g.fillRect(0,0,490,275);
    for(let i=0;i<1300;i++){g.fillStyle=i%2?"#fff9cc15":"#16201f19";g.fillRect(random(i+1)*490,random(i+555)*275,random(i+1111)*17+.5,.7);}
    g.fillStyle="#263b3a";g.fillRect(31,43,250,61);g.fillStyle="#d6dd93";g.font="bold 21px Menlo,monospace";g.fillText("MERGE MINER",48,81);
    for(let i=0;i<20;i++){g.fillStyle="#3e524d";g.fillRect(313+i*6,35,2.7,118);}
    g.fillStyle="#2c4540";g.font="bold 15px Menlo,monospace";g.fillText("PARENT HEADER",33,150);
    g.fillStyle="#2c4440";g.fillRect(34,183,224,6);g.fillStyle="#bbcc6c";g.fillRect(34,183,93,5);
    return {top,primary:ticket("WORK RECEIPT",[["PARENT HASH",f.parent.slice(0,12)],["CHILD HASH",f.child.slice(0,12)],["NONCE",String(f.nonce)]],"SYSCOIN WORK","#2e4940"),
      branch:ticket("COMMITMENT",[["CHILD HEADER",f.child.slice(0,12)],["AUXILIARY ROOT",f.auxRoot.slice(0,12)],["PARENT COINBASE",f.coin.slice(0,12)]],"MERKLE PATH 01","#9d351a"),
      tx:ticket("TRANSACTION",[["COINBASE HASH",f.coin.slice(0,12)],["PARENT TX ROOT",f.txRoot.slice(0,12)],["PARENT HASH",f.parent.slice(0,12)]],"MERKLE PATH 02","#75407c"),
      bitcoin:ticket("CHAIN LOOKUP",[["PARENT HASH",f.parent.slice(0,12)],["ACTIVE CHAIN","YES"],["CONFIRMATIONS","2"]],"ILLUSTRATIVE VIEW","#8d331c")};
  }
  function background(scene,t){
    const colors=[["#f6eacc","#e4d5ab","#bbaf82"],["#101e17","#152717","#060d0b"],["#f6e7bf","#e0d1aa","#c3ac88"],["#392c3c","#302034","#171b24"],["#17263d","#253958","#101c32"],["#13241d","#344333","#171d18"],["#fb9c73","#ec835b","#c16544"]];
    ctx.fillStyle=lin(0,0,width,height,colors[scene]);ctx.fillRect(0,0,width,height);
    if([0,2,6].includes(scene)){
      // Window light falls on the same desk in all three daylight scenes.
      ctx.save();ctx.translate(width*.81,height*.11);ctx.rotate(-.43);
      for(let i=0;i<8;i++){ctx.fillStyle="#fff6d812";ctx.fillRect(-width*.65+i*width*.13,-height,width*.065,height*2.3);}
      ctx.restore();glow(width*.38,height*.23,Math.max(width,height)*.63,"#fff7d121");
    }else glow(width*.77,height*.32,Math.max(width,height)*.5,scene===5?"#bfce9130":"#9dbaab16");
  }
  function inBox(rect,draw){
    const [x,y,w,h]=rect,sc=Math.min(w/800,h/530);ctx.save();
    ctx.translate(x+(w-800*sc)/2,y+(h-530*sc)/2);ctx.scale(sc,sc);draw();ctx.restore();
  }
  function machine(t){
    const p=(x,d,z)=>[394+.94*x+.52*d,343+.20*x-.39*d-z];
    ctx.save();ctx.filter="blur(13px)";ellipse(409,402,234,47,"#42382445",.10);ctx.restore();
    shape([p(-190,-111,11),p(184,-111,11),p(184,114,11),p(-190,114,11)],"#353d34");
    shape([p(-190,-111,12),p(184,-111,12),p(184,-111,141),p(-190,-111,141)],lin(131,190,532,381,["#3b524a","#596454","#283c35"]),"#30453c",2);
    shape([p(184,-111,12),p(184,114,12),p(184,114,141),p(184,-111,141)],lin(525,152,640,381,["#9ca58c","#627b69","#3e544a"]),"#4b6255",2);
    mapImage(textures.top,p(-190,114,141),p(184,114,141),p(-190,-111,141));
    line([p(-190,-111,142),p(184,-111,142),p(184,114,142)],"#d7d8b3",2.7);
    // Brushed metal spindle, lit across its circular profile.
    const hub=(x,a)=>p(x,91+40*Math.cos(a),183+40*Math.sin(a));
    for(let i=0;i<56;i++){
      const a=i/56*Math.PI*2,b=(i+1)/56*Math.PI*2;
      if(Math.cos(a)>.0&&Math.sin(a)<.0)continue;
      const v=Math.round(89+117*clip(.5+.5*Math.sin(a+.45)));
      shape([hub(-161,a),hub(163,a),hub(163,b),hub(-161,b)],"rgb("+v+","+(v-13)+","+(v-44)+")");
    }
    shape(Array.from({length:60},(_,i)=>hub(163,i*Math.PI*2/60)),lin(503,85,620,229,["#cbb375","#584b30","#a68e58"]),"#786741",2);
    ellipse(...p(164,91,183),11,22,"#3d3e31",-.42);
    for(let x=-155;x<160;x+=6)line([hub(x,2.9),hub(x,2.03),hub(x,1.48)],"#342c1829",.75);
    shape([p(-162,-112,126),p(154,-112,126),p(154,-112,96),p(-162,-112,96)],"#172522","#aab297",2.2);
    for(let x=-159;x<155;x+=11)line([p(x,-113,104),p(x+3,-113,120)],"#596658",1);
    for(const [x,d] of [[-176,100],[174,100],[-176,-95],[174,-95]]){
      const a=p(x,d,142);ellipse(...a,4.2,2.5,"#333e34");line([[a[0]-2,a[1]+1],[a[0]+2,a[1]-1]],"#c8c3a9",.8);
    }
    for(let k=0;k<15;k++)line([p(185,-82+k*10,32),p(185,-82+k*10,80)],"#374c40",2.4);
    function edge(u,right){
      const feed=.84+.12*Math.sin(t*.47),v=u*feed;
      return p((right?126:-126)+Math.sin(v*3.2)*8,-114-121*Math.sin(v*2.2)-21*v,
        111-150*v*v+16*Math.sin(v*4)+9*Math.sin(t*.67)*v*v);
    }
    for(let i=0;i<46;i++){const u=i/46,v=(i+1)/46;const a=edge(u,false),b=edge(u,true),d=edge(v,false);
      mapImage(textures.primary,a,b,d,u*740,v*740);
      const shade=clip(.2*Math.sin(u*5.8)+.07,0,.23);shape([a,b,edge(v,true),d],"rgba(68,51,30,"+shade+")");
    }
  }
  function cover(t){inBox(portrait?[-.07*width,.36*height,1.18*width,.58*height]:[.39*width,.12*height,.67*width,.83*height],()=>{const zoom=1+.14*smooth((t-5)/2);ctx.translate(400*(1-zoom),230*(1-zoom));ctx.scale(zoom,zoom);machine(t);});}
  function tunnel(t,f){
    const horizon=[width*(portrait?.54:.72),height*(portrait?.54:.47)],base=height*.97;
    ctx.save();ctx.beginPath();ctx.rect(0,height*(portrait?.43:.42),width,height);ctx.clip();
    for(let row=0;row<19;row++){
      const u=((row+t*.75)%19)/19,depth=u*u, y=mix(horizon[1],base,depth);
      line([[0,y],[width,y]],"#8ab965"+Math.round(10+42*depth).toString(16).padStart(2,"0"),.7+depth);
      for(let c=-4;c<=5;c++){
        const x=horizon[0]+c*width*.31*depth;
        if(depth>.055&&x>-200&&x<width)text(f.prior[Math.abs(c*7+row)%f.prior.length].slice(0,14),x,y-4,3+depth*(portrait?19:22),"rgba(173,217,104,"+(.26+depth*.48)+")");
      }
    }
    for(let c=-8;c<=8;c++)line([horizon,[horizon[0]+c*width*.26,base]],"#81ac5e55",1);
    ctx.restore();
    const sx=portrait?width*.07:width*.57,sy=portrait?height*.55:height*.48,sw=portrait?width*.87:width*.38;
    ctx.fillStyle="#172418";ctx.fillRect(sx,sy,sw,sw*.235);ctx.strokeStyle="#b6da73";ctx.lineWidth=1;ctx.strokeRect(sx,sy,sw,sw*.235);
    const candidate=Math.min(40,Math.floor(t*8));
    text("PARENT HEADER   /   NONCE "+(f.nonce-40+candidate),sx+sw*.045,sy+sw*.066,sw*.025,"#b6d387");
    text((candidate===40?f.parent:f.prior[candidate]).slice(0,12)+"…",sx+sw*.045,sy+sw*.165,sw*.085,"#e8ff98","bold");
    const scan=(t*.18)%1;line([[sx+scan*sw,sy],[sx+scan*sw,sy+sw*.235]],"#e4fa92a3",2);
  }
  function fold(tex,x,y,w,depth,phase,reverse){
    function point(v,right){
      const a=v*Math.PI*2.12+.28, open=smooth(phase);
      const wave=Math.sin(a)*depth*(1-open*.7), bend=Math.sin(a-.35)*depth*(.61-.39*open);
      return [x+(right?.98:0)*w+v*(reverse?-44:48)+wave*.55,
              y+v*w*1.42*(.55+open*.32)+bend+(right?-(reverse?-1:1)*w*.1:0)];
    }
    for(let i=0;i<60;i++){
      const u=i/60,v=(i+1)/60,a=point(u,false),b=point(u,true),c=point(v,true),d=point(v,false);
      mapImage(tex,a,b,d,u*740,v*740);
      const value=clip(.16+.23*Math.cos(u*6.64+.28)*(1-smooth(phase)*.45),0,.39);
      shape([a,b,c,d],"rgba(52,38,32,"+value+")");
    }
  }
  function proof(t,parent,f){
    const rect=portrait?[-.055*width,.38*height,1.11*width,.56*height]:parent?[.41*width,.12*height,.64*width,.79*height]:[-.07*width,.13*height,.69*width,.81*height];
    inBox(rect,()=>{
      const expand=smooth((t+.6)/3.4), osc=Math.sin(t*.45)*3;
      const x=parent?282:312;
      ctx.save();ctx.filter="blur(10px)";ellipse(x+107,406,170,41,parent?"#08040888":"#46381d45",-.09);ctx.restore();
      // Fragments of the preceding sheet enter the same physical join from the other side.
      fold(parent?textures.branch:textures.primary,x-143-expand*30,130+osc,172,38,.32,parent);
      fold(parent?textures.tx:textures.branch,x+osc,67,262,52,expand,parent);
      const wires=parent?"#ddabed":"#9c361d",label=parent?"Parent transaction root":"Auxiliary root";
      const y=parent?220:205,cut=x+221,off=x+270;
      const trace=[[cut,y],[off,y-20],[off+22,y-46]];
      line(trace,wires,1.7);const pulse=(t*.43)%1;
      ellipse(mix(cut,off,pulse),mix(y,y-20,pulse),3.4,3.4,wires);
      // The label sits on the desk outside the inked sheet.
      text(label,off+45,y-75,portrait?20:18,parent?"#ffe9ff":"#64291d","bold","center");
      const short=(parent?f.txRoot:f.auxRoot).slice(0,8);
      text(short+"…",off+45,y-52,portrait?17:15,wires,"mono","center");
    });
  }
  function gauge(t,f){
    const rect=portrait?[.01*width,.37*height,.98*width,.55*height]:[.075*width,.39*height,.86*width,.48*height];
    const draw=()=>{
      const x=77,right=705,toX=n=>x+(right-x)*n/255;
      const entrance=smooth((t+.7)/2.2),scanner=toX(mix(245,f.prefix,entrance));
      for(const [y,label,lim,color,tint] of [[portrait?158:66,"SYSCOIN",255,"#e8cc80","#949d77"],[portrait?333:174,"BITCOIN",63,"#f2a26c","#a77058"]]){
        text(label,x,y-34,22,color,"bold");text("LIMIT  "+lim.toString(16).toUpperCase().padStart(4,"0")+"…",right,y-35,19,color,"mono","right");
        const end=toX(lim);shape([[x,y],[right,y],[right-14,y+50],[x-14,y+50]],"#152337","#6c7c8e",1);
        shape([[x,y],[end,y],[end-14,y+50],[x-14,y+50]],lin(x,y,end,y+32,[tint,color,tint]));
        for(let j=0;j<=255;j+=4){const xx=toX(j);line([[xx,y+4],[xx-4,y+(j%16===0?24:12)]],j<=lim?"#273448":"#66717c",1);}
        line([[end,y-6],[end-16,y+55]],color,3);
      }
      line([[scanner,portrait?120:40],[scanner,portrait?386:224]],"#faf5e0",3);
      ellipse(scanner,portrait?156:66,7,7,"#faf5e0");ellipse(scanner,portrait?331:174,7,7,"#faf5e0");
      text("HASH  001F…",scanner,portrait?432:249,20,"#fff3c6","mono","center");
      text("Leading hexadecimal digits",399,portrait?500:278,14,"#b8ccde","mono","center");
    };
    if(portrait)inBox(rect,draw);else{
      const scale=Math.min(width*.76/800,height*.47/290);
      ctx.save();ctx.translate((width-800*scale)/2,height*.45);ctx.scale(scale,scale);draw();ctx.restore();
    }
  }
  function routes(t,onChain){
    const rect=portrait?[-.025*width,.38*height,1.05*width,.5*height]:[.36*width,.1*height,.68*width,.78*height];
    inBox(rect,()=>{
      const haze=ctx.createRadialGradient(508,190,4,508,190,275);haze.addColorStop(0,"#a6bb8d34");haze.addColorStop(1,"transparent");ctx.fillStyle=haze;ctx.fillRect(0,0,800,530);
      const joint=[330,296],top=[[330,296],[420,242],[493,185],[586,154],[688,127]],low=[[330,296],[441,316],[530,301],[629,276]],start=[[45,434],[141,381],[233,347],joint];
      for(const [pts,hot] of [[start,true],[top,!onChain],[low,onChain]]){
        const lineColor=hot?"#c9d998":"#6c7b6c";
        // Parallel lines and closely spaced sleepers give the chain view the depth of a real track.
        for(let i=1;i<pts.length;i++){
          const [a,b]=[pts[i-1],pts[i]],dx=b[0]-a[0],dy=b[1]-a[1],d=Math.hypot(dx,dy),nx=-dy/d,ny=dx/d;
          for(let n=0;n<d;n+=8){const u=n/d,px=mix(a[0],b[0],u),py=mix(a[1],b[1],u);
            line([[px-nx*8,py-ny*8],[px+nx*8,py+ny*8]],hot?"#8a9177":"#434c43",2.5);}
          for(const n of [-4,4])line([[a[0]+nx*n,a[1]+ny*n],[b[0]+nx*n,b[1]+ny*n]],lineColor,2);
          if(hot){const u=(t*.24+i*.11)%1,xx=mix(a[0],b[0],u),yy=mix(a[1],b[1],u);glow(xx,yy,15,"#e9fa966a");ellipse(xx,yy,3,3,"#effac4");}
        }
        pts.forEach(([x,y])=>{ellipse(x+3,y+5,19,7,"#0a140b88",-.20);shape([[x-12,y-2],[x,y-9],[x+12,y-3],[x,y+4]],hot?"#c8d8a4":"#798578",lineColor,1);
          shape([[x-12,y-2],[x,y+4],[x,y+10],[x-12,y+5]],hot?"#748264":"#4b554a");shape([[x,y+4],[x+12,y-3],[x+12,y+4],[x,y+10]],hot?"#aab992":"#63705e");});
      }
      const [px,py]=low[2];ctx.strokeStyle="#f5c96e";ctx.lineWidth=2.5;ctx.beginPath();ctx.ellipse(px,py,23,14,-.13,0,Math.PI*2);ctx.stroke();
      line([[px,py+15],[px,py+43],[px+24,py+43]],"#eec77c",1.5);text("001f9a94…",px+30,py+48,18,"#f5cd84");
      const pos=onChain?[621,231]:[606,104];text("ACTIVE CHAIN",pos[0],pos[1],17,"#dbe9b2","mono","center");
      text(onChain?"2 CONFIRMATIONS":"−1 CONFIRMATIONS",376,487,27,onChain?"#d5ee9f":"#f5cf83","bold","center");
    });
  }
  function ending(t){
    const r=portrait?[-.01*width,.40*height,1.02*width,.51*height]:[.17*width,.33*height,.69*width,.64*height];
    inBox(r,()=>{
      const u=smooth((t+.8)/2.2);
      for(const [tex,x,y,rot] of [[textures.primary,150,64,-.14],[textures.bitcoin,364,74,-.2+.48*u]]){
        ctx.save();ctx.translate(x,y+(1-u)*30);ctx.rotate(rot);ctx.shadowBlur=22;ctx.shadowColor="#5a29114c";ctx.shadowOffsetY=12;
        ctx.drawImage(tex,0,0,221,366);ctx.restore();
      }
    });
  }
  return (canvas,scene,local,active,fixture)=>{
    if(!textures)textures=materials(fixture);
    const bounds=canvas.getBoundingClientRect(),dpr=Math.min(devicePixelRatio||1,1.7);
    width=bounds.width;height=bounds.height;portrait=width/height<=1||width<=700;
    const w=Math.round(width*dpr),h=Math.round(height*dpr);if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
    ctx=canvas.getContext("2d",{alpha:false});ctx.setTransform(dpr,0,0,dpr,0,0);
    const draw=(act,seconds,view)=>{
      background(act,seconds);
      [()=>cover(seconds),()=>tunnel(seconds,fixture),()=>proof(seconds,false,fixture),()=>proof(seconds,true,fixture),
       ()=>gauge(seconds,fixture),()=>routes(seconds,view),()=>ending(seconds)][act]();
    };
    if(scene>0&&local<.75){
      // The edge of the previous sheet rolls across the set. Both views can be reconstructed at any timestamp.
      const u=smooth((local+.10)/.85),edge=mix(-width*.22,width*1.22,u),tilt=width*.1;
      draw(scene,local,active);ctx.save();ctx.beginPath();
      if(portrait||scene===4||scene===6)ctx.rect(0,height*.43,width,height*.48);
      else if(scene===2)ctx.rect(0,height*.11,width*.56,height*.75);
      else ctx.rect(width*.49,height*.13,width*.51,height*.72);
      ctx.clip();ctx.save();ctx.beginPath();ctx.moveTo(edge+tilt,0);ctx.lineTo(width,0);ctx.lineTo(width,height);ctx.lineTo(edge-tilt,height);ctx.closePath();ctx.clip();
      draw(scene-1,[10,11,11,12,13,14][scene-1],scene===6);ctx.restore();
      shape([[edge+tilt-3,0],[edge+tilt+8,0],[edge-tilt+8,height],[edge-tilt-3,height]],"#f7e5b290");ctx.restore();
    }else draw(scene,local,active);
  };
})();
