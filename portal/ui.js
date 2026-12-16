export const $ = id => document.getElementById(id);
export const text = (id,value) => { $(id).textContent=value; };
export function node(tag, cls, value) {
  const item=document.createElement(tag);
  if(cls) item.className=cls;
  if(value != null) item.textContent=value;
  return item;
}

export function citation(raw,title=""){
  if(typeof raw!=="string"||raw.length>2048||!/^https?:\/\//i.test(raw))return;
  try{
    const url=new URL(raw);
    if(url.username||url.password)return;
    const label=typeof title==="string"&&title.trim()?title.trim().slice(0,140)+" · "+url.host:raw;
    const a=node("a","citation",label);
    a.href=url.href;a.target="_blank";a.rel="noopener noreferrer";
    return a;
  }catch{return;}
}

export function answerWithSources(answer){
  const value=node("p","answer");
  let offset=0;
  for(const match of answer.matchAll(/https?:\/\/[^\s<>"\x60]+/gi)){
    const raw=match[0].replace(/[.,!?:;)\]}]+$/,"");
    const a=citation(raw);
    if(a){
      value.append(answer.slice(offset,match.index),a);
      offset=match.index+raw.length;
    }
  }
  value.append(answer.slice(offset));
  return value;
}
