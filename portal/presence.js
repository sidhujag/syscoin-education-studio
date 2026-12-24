// Render only the approved original portrait, never prerecorded camera footage.
export function createPortrait(image,onChange=()=>{}){
  const canvas=document.createElement("canvas"),still=new Image();
  canvas.width=1280;
  canvas.height=720;
  const ctx=canvas.getContext("2d",{alpha:false});
  let state="loading",timer;
  function clear(){
    ctx.fillStyle="#161e25";
    ctx.fillRect(0,0,canvas.width,canvas.height);
  }
  function release(){
    clearTimeout(timer);
    still.onload=still.onerror=null;
    still.removeAttribute("src");
  }
  function finish(next){
    if(state!=="loading")return;
    state=next;
    release();
    onChange(next);
  }
  clear();
  queueMicrotask(()=>{
    if(state!=="loading")return;
    try{
      const {url,x=0,y=0,grid=1}=image||{};
      const src=new URL(url,location.href);
      if(src.origin!==location.origin||!["https:","http:"].includes(src.protocol)||
          ![grid,x,y].every(Number.isInteger)||grid<1||x<0||x>=grid||y<0||y>=grid)throw Error();
      still.onload=()=>{
        try{
          const sw=still.naturalWidth/grid,sh=still.naturalHeight/grid;
          // Keep a gutter inside a sprite tile to avoid a neighbouring face.
          const inset=grid>1?1:0,w=sw-inset*2,h=sh-inset*2;
          if(w<=0||h<=0)throw Error();
          const scale=Math.min(canvas.width/w,canvas.height/h),dw=w*scale,dh=h*scale;
          ctx.drawImage(still,sw*x+inset,sh*y+inset,w,h,(canvas.width-dw)/2,(canvas.height-dh)/2,dw,dh);
          finish("portrait");
        }catch{finish("error");}
      };
      still.onerror=()=>finish("error");
      timer=setTimeout(()=>finish("error"),8000);
      still.src=src.href;
    }catch{finish("error");}
  });
  return {canvas,stop(){
    state="stopped";
    release();
    clear();
  }};
}
