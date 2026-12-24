// Built-in assets or a content-bound same-origin approved appearance.
export function portraitImage(key){
  if(typeof key!=="string")return null;
  if(/^a[0-9a-f]{64}$/.test(key))return {url:"/api/studio?op=appearance-image&asset="+key.slice(1),x:0,y:0,grid:1};
  if(!/^p(?:0[1-9]|1[0-6])$/.test(key))return null;
  const i=Number(key.slice(1))-2;
  return i<0?{url:"/p01.png",x:0,y:0,grid:1}:{url:"/team.png",x:i%4,y:Math.floor(i/4),grid:4};
}
export function portraitStyle(key){
  const picture=portraitImage(key);
  if(!picture)return null;
  const {url,x,y,grid}=picture;
  return {backgroundImage:'url("'+url+'")',backgroundSize:grid===1?"cover":"400% 400%",
    backgroundPosition:grid===1?"center":x*100/3+"% "+y*100/3+"%"};
}
