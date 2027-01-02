// The shell owns the session and chat. Native controls use the same operations
// as the headless SDK. Opted-in provider markup stays inside the isolated relay.
import {node,showProgress,evidenceLabels,evidenceLabel,releaseUsage,reviewProgress,operatorGroupEvidence,button as control,selectableButton,line,labelPair,pathIcon,memberLookup,refreshMemberLookup,calendarDate,elementPlacement,watchFreshTabLanding,watchReaderScroll,watchFocusedReader,ownedReader,visibleName,authoredDisplayName,referenceKinds,referenceKind,referenceTitle,identitySuffixes,exactKeyLabels,displayMark,memberDisplayName,setMemberName,setButtonDestination,trimUnicodeWhitespace,decimalKey} from "./ui.js";

const symbols={
  back:"M15 5l-7 7 7 7",close:"M6 6l12 12M6 18 18 6",
  expand:"M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6",
  restore:"M10 4v6H4m16 0h-6V4m0 16v-6h6M4 14h6v6",
  pin:"M14 3l7 7-4 1-4 5-1 4-8-8 4-1 5-4zM8 16l-5 5",
  search:"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6",
  lock:"M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3m-4 4v3",
  next:"M9 5l7 7-7 7",ok:"M4 12l5 5L20 6"
};
const icon=name=>pathIcon(symbols[name]);
const button=(text,run,cls="")=>control(text,run,"ap-btn "+cls);
function toolButton(name,label,run){
  const b=button("",run,"ap-icon");
  b.title=label;b.ariaLabel=label;b.append(icon(name));return b;
}
const div=(cls,...children)=>{
  const el=node("div","ap-"+cls);el.append(...children);return el;
};
const hint=text=>node("p","ap-hint",text);
const heading=text=>node("h3","ap-title",text);
// Names and providers need not be unique. Keep the installation visible
// from selection through review, even when it is the sole search hit.
export const appSource=a=>line(a.provider,!a.native&&(a.app||a.id));
// Keep the exact current shared-message identity in both list and reader.
const sharedEventReference=c=>Number.isSafeInteger(c.event)&&c.event>0?"Message #"+c.event:"";
// The search API counts Unicode code points. Native maxlength clips UTF-16
// units and can silently send a different query. Local filters send nothing.
export function appQueryError(query){
  if(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u.test(query||""))return "Use plain text for search.";
  let size=0;
  for(const _ of query||"")if(++size>160)return "Use up to 160 characters.";
  return "";
}
const appPreference=a=>a.enabled===true?"Enabled for you":a.enabled===false?"Off for you":"Enabled state unknown";
const exact=value=>JSON.isRawJSON?.(value);
const display=value=>exact(value)?value.rawJSON:typeof value==="boolean"?(value?"Yes":"No"):String(value);
// Older browsers and custom clients may have already rounded an integer
// before the panel received it. A rounded enum or default is not consent.
const unsafe=value=>typeof value==="number"&&Number.isInteger(value)&&!Number.isSafeInteger(value);
function rounded(value){
  return unsafe(value)||value&&typeof value==="object"&&Object.values(value).some(rounded);
}
// Reading a token and writing it back are separate capabilities. With
// both, integer IDs are raw tokens and large scientific measurements
// (which JS also classifies as integers) can still be plotted.
const lossless=()=>JSON.rawJSON&&JSON.isRawJSON&&JSON.parse("0",(_,v,context)=>context?.source==="0");
const lostDigits=r=>!lossless()&&rounded(r.data);
const label=text=>String(text).replaceAll("_"," ").replace(/^\w/,s=>s.toUpperCase());
// Keep readable field and column labels without turning two different
// saved names into the same visible name (or an empty-looking label).
function fieldNames(keys,format=label){
  const names=keys.map(key=>{const name=format(key);return [key,name,visibleName(name)];});
  // Keep raw keys in the data and use visible JSON escapes only when
  // an exact quoted label is needed.
  // Space is escaped in exact labels too: accessible names collapse
  // repeated spaces even when the visible quoted text differs.
  const exactName=key=>JSON.stringify(key).replace(/[^\x21-\x7e]/g,ch=>
    "\\u"+ch.charCodeAt(0).toString(16).padStart(4,"0"));
  const counts=new Map(),quoted=new Set(),used=new Set();
  for(const [,,text] of names)counts.set(text,(counts.get(text)||0)+1);
  for(const [key,,text] of names){
    if(!text||counts.get(text)>1){quoted.add(key);used.add(visibleName(exactName(key)));}
  }
  // Literal quotation marks can themselves appear in a key. Don't let a
  // humanized label collide with one of the newly explicit exact names.
  let changed;
  do{
    changed=false;
    for(const [key,,text] of names)if(!quoted.has(key)&&used.has(text)){
      quoted.add(key);used.add(visibleName(exactName(key)));changed=true;
    }
  }while(changed);
  return new Map(names.map(([key,name])=>[key,quoted.has(key)?{name:exactName(key),exact:true}:{name,exact:false}]));
}
const id=()=>crypto.randomUUID();
const identity=app=>({app:app.id,revision:app.revision});
const when=time=>time?new Date(time*1000).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}):"";
const timestamp=value=>Number.isSafeInteger(value)&&value>0&&value<8640000000000;
const receiptRef=r=>r.request_id?"#"+r.request_id.slice(-8):"";
function receiptMarker(text){
  const mark=node("bdi","ap-kind ap-operation-key ap-receipt-key",text);
  mark.dir="ltr";return mark;
}
const logo=name=>node("span","ap-mark",displayMark(name.trim()||"A"));
const stateName={succeeded:"Saved",unconfirmed:"Unconfirmed",withheld:"Withheld",failed:"Failed"};
const findKind={...referenceKinds,person:"Person",app:"App",operation:"Operation"};
const findKinds={people:["person"],tools:["tool"],knowledge:["note","guide","method"],
  reports:["solution"],apps:["app"],operations:["operation"]};
const findLabel=key=>key==="tools"?"Tools & skills":key==="reports"?"Field reports":label(key);
const sourceKind=item=>item.kind==="tool"&&item.skill?"Skill":findKind[item.kind];
function sourceLabel(item,{exactKnowledge=false,opening=false}={}){
  const evidence=exactKnowledge||item.kind==="tool"?evidenceLabel(item):evidenceLabels[item.status];
  return line(opening?"Open "+sourceKind(item).toLowerCase():sourceKind(item),item.kind==="solution"?"Unverified":evidence,
    item.kind==="operation"?item.name:"",item.app?appSource(item):item.provider||item.byline,
    item.kind==="app"?appPreference(item):"");
}
function status(text=""){
  const el=hint(text);el.setAttribute("role","status");return el;
}
// These persistent regions also announce subsequent errors or confirmations.
// The temporary spinner should not create a second announcement inside them.
const progressInStatus=(el,text,slow,updateSlow)=>showProgress(el,text,slow,{announce:false,updateSlow});
const declined="Studio declined this change.";
const unavailable="This operation is no longer available to you.";
function row(title,subtitle,run,name,{selectable=false}={}){
  const activate=event=>{
    // WebKit may leave focus on the dialog after a click or tap. Give
    // Back the same row and reading position as a keyboard activation.
    b.focus({preventScroll:true});
    return run(event);
  };
  const b=selectable?selectableButton(node("div","ap-btn ap-row"),activate):button("",activate,"ap-row");
  if(name)b.append(logo(name));
  const copy=node("span","ap-copy");
  copy.append(...labelPair(title,subtitle));
  const forward=icon("next");forward.classList.add("ap-forward");
  b.append(copy,forward);return b;
}
// The array supplies order only. Keep the exact values in the document and
// treat the sparkline as a visual aid, with no assumed units or time scale.
function series(values,list){
  const low=Math.min(...values),high=Math.max(...values);
  const scale=Number.isFinite(high-low)?1:2; // Opposite finite extremes can overflow on subtraction.
  const span=high/scale-low/scale;
  const points=values.map((v,i)=>{
    const fraction=span?(high/scale-v/scale)/span:0.5;
    return (4+292*i/(values.length-1)).toFixed(2)+","+(8+84*fraction).toFixed(2);
  });
  function svg(tag,attrs,...children){
    const el=document.createElementNS("http://www.w3.org/2000/svg",tag);
    for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);
    el.append(...children);return el;
  }
  const fill="series-"+id(),stroke={stroke:"currentColor","vector-effect":"non-scaling-stroke"};
  const chart=svg("svg",{viewBox:"0 0 300 100",preserveAspectRatio:"none"},
    svg("defs",{},svg("linearGradient",{id:fill,x2:0,y2:1},
      svg("stop",{"stop-color":"currentColor","stop-opacity":0.24}),
      svg("stop",{offset:1,"stop-color":"currentColor","stop-opacity":0}))),
    svg("path",{...stroke,d:"M4 8H296 M4 50H296 M4 92H296","stroke-width":1,"stroke-dasharray":"2 5",opacity:0.28}),
    svg("polygon",{points:"4,100 "+points.join(" ")+" 296,100",fill:"url(#"+fill+")"}),
    svg("polyline",{...stroke,points:points.join(" "),"stroke-width":2}),
    svg("path",{...stroke,d:"M"+points.at(-1)+"h0.01","stroke-width":6}));
  const range=div("range",node("span","",high));
  if(low!==high)range.append(node("span","",low));
  const plot=div("plot",range,chart);
  plot.ariaHidden="true";
  list.role="list";list.ariaLabel=values.length+" values in order";
  return div("series",plot,list);
}
function resultBody(result,choose,restoreDetails=false){
  const data=result.data;
  // Native Knowledge's status codes describe evidence, not absolute proof.
  // Other apps own their own status meanings, even with similar row shapes.
  const knownEvidence=item=>result.native===true&&result.app==="studio.knowledge"&&
    (item?.kind==="method"||item?.kind==="tool"||item?.kind==="note")?evidenceLabel(item):null;
  const knowledgeReceipt=typeof choose==="function"&&result.native===true&&result.app==="studio.knowledge";
  // Use the same readable titles as Find for direct Knowledge results.
  // Receipt JSON, the original summary and action arguments stay exact.
  const displayTitle=item=>knowledgeReceipt&&typeof item?.key==="string"?referenceTitle(item):item?.title;
  const named=(knownEvidence(data)||displayTitle(data)!==data?.title)&&result.summary===data.title+" · "+data.status;
  const body=div("result",node("p","ap-answer",named?displayTitle(data):result.summary));
  if(data==null)return body;
  if(lostDigits(result)){
    body.append(hint("This browser can’t show the exact digits. Check the receipt in the SDK or a newer browser."));
    return body;
  }
  // Private built-in results may include choices for this same installation.
  // Shared objects, provider data and old receipts never create controls.
  const actions=choose&&Array.isArray(result.actions)?result.actions:[];
  const times=new Set(choose&&Array.isArray(result.timestamps)?result.timestamps:[]);
  function addChoices(parent,choices){
    if(!choices.length)return;
    const buttons=div("choices");
    // A touch user needs the target even when the preview budget ran out.
    const omitted=parent.firstElementChild?.classList.contains("ap-empty");
    for(const action of choices){
      const description=line(action.label,action.target);
      const b=button(omitted?description:action.label,()=>choose(action));
      b.ariaLabel=description;
      b.title=action.target;
      b.dataset.returnKey="choice:"+actions.indexOf(action);
      buttons.append(b);
    }
    parent.append(buttons);
  }
  // Bound the native preview even for many tiny or deeply nested values.
  // The original structured result remains available without another call.
  let remaining=200;
  // Only restore a keyed disclosure when uniqueness can be established
  // within the bounded result, including rows outside the visible preview.
  const readerKeys=new Map();
  let keyBudget=remaining;
  function countReaderKeys(value){
    if(!value||typeof value!=="object")return true;
    if(typeof value.key==="string"&&value.key.trim())
      readerKeys.set(value.key,(readerKeys.get(value.key)||0)+1);
    for(const key in value)if(Object.hasOwn(value,key)){
      if(--keyBudget<0||!countReaderKeys(value[key]))return false;
    }
    return true;
  }
  const keyedDetails=restoreDetails&&countReaderKeys(data);
  // A list of titled summaries reads as a single column. Use only the
  // record shape, with the same authorized choices and exact field values.
  const titled=item=>item&&typeof item.title==="string"&&visibleName(displayTitle(item))&&
    typeof item.summary==="string"&&item.summary.trim();
  // Compare complete accessible names without rewriting visible labels.
  const labelKey=text=>visibleName(text).toLowerCase();
  const titleKey=item=>labelKey(displayTitle(item));
  function disambiguateLabels(entries,context){
    if(entries.length<2)return;
    const keys=entries.map(el=>labelKey(el.ariaLabel)),used=new Set(keys),seen=new Set(),repeated=new Set();
    if(context){
      for(const key of keys){if(seen.has(key))repeated.add(key);seen.add(key);}
      seen.clear();
    }
    for(const [index,el] of entries.entries()){
      const key=keys[index],duplicate=context?repeated.has(key):seen.has(key);
      seen.add(key);
      if(!duplicate)continue;
      const base=context?context(el):el.ariaLabel,suffix="Result "+(index+1);
      let name=base,attempt=1;
      if(used.has(labelKey(name)))name=line(base,suffix);
      while(used.has(labelKey(name)))name=line(base,suffix+" ("+(++attempt)+")");
      el.ariaLabel=name;
      used.add(labelKey(name));
    }
  }
  function tableContext(table){
    // Existing visible fact labels give repeated tables reading context.
    // An anonymous array item can still share a path: use result order then.
    const parents=[],own=table.closest(".ap-table-wrap").parentElement;
    for(let field=table.closest("dd");field;field=field.parentElement.closest("dd")){
      if(field!==own)parents.unshift(field.previousElementSibling.textContent);
    }
    return line(table.ariaLabel,...parents);
  }
  // Each authored hard line keeps its own bidi wrapping context. Keep the
  // literal separators for selection/copy; empty lines need no wrapper.
  function articleParagraph(value){
    const paragraph=node("p"),lines=String(value??"").split("\n");
    for(const [i,line] of lines.entries()){
      if(i)paragraph.append("\n");
      if(!line)continue;
      const part=node("span","ap-prose-line",line);
      part.dir="auto";paragraph.append(part);
    }
    return paragraph;
  }
  function reading(row,item,depth,steps,duplicate=0){
    const {title:raw,summary,...fields}=item,title=displayTitle(item);
    const note=[],details={},full=item===data;
    if(!full||result.summary!==raw&&!result.summary?.startsWith(raw+" · "))row.append(node("h4","",title));
    for(const key of ["status","kind","byline","scope"]){
      if(typeof fields[key]!=="string")continue;
      const text=fields[key];
      const repeated=key==="byline"&&text===item.scope||
        key==="kind"&&typeof item.scope==="string"&&item.scope.toLowerCase().endsWith(" "+text.toLowerCase());
      if(repeated||key==="status"&&text==="reference")details[key]=text;
      else if(text)note.push(key==="status"?(knownEvidence(item)||label(text)):key==="kind"&&knowledgeReceipt?(sourceKind(item)||label(text)):key==="kind"?label(text):text);
      delete fields[key];
    }
    if(knowledgeReceipt&&item.kind==="tool"&&item.skill===true)delete fields.skill;
    if(note.length)row.append(node("small",item.status==="contested"?"ap-contested":"",line(...note)));
    if(full){
      // A summary can be a clipped copy of the full text. Keep a distinct
      // abstract, but don't make the reader wade through the same text twice.
      // Match the server's split and join for comparison only.
      const text=fields.body.split(/[\p{White_Space}\x1c-\x1f]+/u).filter(Boolean).join(" ");
      // Only a marked preview can stop inside a word or number.
      const excerpt=summary.endsWith("…")?summary.slice(0,-1):"";
      const clipped=excerpt.length>0&&excerpt.length<text.length&&text.startsWith(excerpt);
      if(summary!==fields.body&&summary!==text&&!text.startsWith(summary+" ")&&!clipped)
        row.append(articleParagraph(summary));
      row.append(articleParagraph(fields.body));
      delete fields.body;
      if(typeof fields.example==="string"){
        if(fields.example)row.append(node("strong","","Example"),articleParagraph(fields.example));
        delete fields.example;
      }
      if(fields.version==="")delete fields.version;
      if(fields.checked==="")delete fields.checked;
      // Plain references can carry an empty review record. Keep every
      // counter in view on methods and whenever any evidence is present.
      const counts=["checks","uses","local_checks","local_uses"];
      if(item.status==="reference"&&Array.isArray(fields.evidence)&&!fields.evidence.length&&
         counts.every(key=>fields[key]===0)){
        for(const key of counts){details[key]=0;delete fields[key];}
        delete fields.evidence;
        if(fields.revision===0){details.revision=0;delete fields.revision;}
      }
    }else row.append(articleParagraph(summary));
    const fieldReport=knowledgeReceipt&&item.kind==="note"&&item.scope==="Field report"&&
      typeof item.key==="string"&&/^report:[1-9][0-9]{0,18}$/.test(item.key);
    // Two entries can share a title. Leave their keys visible in that case.
    for(const key of ["key","source","task_key","citation"]){
      if(typeof fields[key]!=="string")continue;
      if(fields[key].trim()){
        if(key==="key"&&duplicate)continue;
        // A field report carries its topic in the reference's source field.
        // Rename only the displayed detail; the original receipt stays intact.
        details[key==="source"&&fieldReport?"topic":key]=fields[key];
      }
      delete fields[key];
    }
    // Public starter guide dates are UTC-midnight sort keys, not an
    // observation instant. Zero means no recorded review date.
    const starter=knowledgeReceipt&&
      item.kind==="guide"&&item.scope==="Public guide"&&typeof item.key==="string"&&/^starter:[a-f0-9]{24}$/.test(item.key);
    if(starter&&(fields.timestamp===0||times.has("timestamp")&&timestamp(fields.timestamp))){
      details.check_date=fields.timestamp===0?"Unknown":calendarDate(fields.timestamp,true);
      delete fields.timestamp;
    }else if(times.has("timestamp")&&Number.isSafeInteger(fields.timestamp)){
      details.timestamp=fields.timestamp;
      delete fields.timestamp;
    }
    // render() accounts for the remaining fields and the disclosure.
    remaining-=Object.keys(item).length-Object.keys(fields).length-Object.keys(details).length;
    if(Object.keys(fields).length)row.append(render(fields,depth,true,null,steps));
    if(Object.keys(details).length){
      const extra=node("details","ap-info"),toggle=node("summary","","Details");
      const key=typeof item.key==="string"&&item.key.trim();
      toggle.ariaLabel=line("Details",title,duplicate&&(key||"Result "+duplicate));
      // Only an exact keyed record in a freshly read stored receipt can
      // identify the same disclosure; ambiguous keys never restore focus.
      if(keyedDetails&&readerKeys.get(item.key)===1)toggle.dataset.returnKey="result-details:"+item.key;
      extra.append(toggle,render(details,depth,true));row.append(extra);
    }
  }
  // Keep a cell's physical column fixed while each authored paragraph
  // chooses its own text direction. Keep the original separators for copy.
  function tableCell(value,depth){
    const cell=node("td"),text=render(value,depth,true);
    if(typeof text!=="string"){cell.append(text);return cell;}
    if(!/[\r\n\u2029]/u.test(text)){
      cell.dir="auto";cell.append(text);return cell;
    }
    // End each paragraph after its own separator. Splitting CRLF or
    // leaving a separator between full-width runs adds an extra line.
    const parts=text.split(/(?<=[\n\u2029])|(?<=\r)(?!\n)/u,remaining+1);
    if(parts.length>remaining){
      cell.append(node("span","ap-empty","See JSON for details"));return cell;
    }
    remaining-=parts.length;
    for(const part of parts)cell.append(node("bdi","",part));
    return cell;
  }
  function render(value,depth=0,inArray=false,group=null,choices=[],groupLabel=null){
    if(value===null)return node("span","ap-empty","Not provided");
    if(value==="")return node("span","ap-empty","Empty text");
    if(typeof value!=="object"||exact(value))return display(value);
    const array=Array.isArray(value),entries=Object.entries(value);
    if(!entries.length)return node("span","ap-empty",array?"No items":"No fields");
    if(depth>=6||entries.length>remaining)return node("span","ap-empty","See JSON for details");
    remaining-=entries.length;
    // A small explicit columns/rows data shape is a presentation block,
    // never a control. Keep the ordinary renderer for every other shape
    // and for native receipts that bind choices to particular rows.
    if(!array&&!actions.length&&entries.length===2&&Array.isArray(value.columns)&&Array.isArray(value.rows)){
      const {columns,rows}=value,cells=columns.length*(rows.length+1);
      const scalar=v=>v===null||typeof v==="string"||typeof v==="boolean"||
        typeof v==="number"&&Number.isFinite(v)||exact(v);
      if(columns.length>=2&&columns.length<=6&&rows.length>=1&&rows.length<=24&&
         cells+rows.length<=remaining&&columns.every(v=>typeof v==="string"&&v.trim()&&v.length<=80)&&
         new Set(columns).size===columns.length&&rows.every(r=>Array.isArray(r)&&r.length===columns.length&&r.every(scalar))){
        remaining-=cells+rows.length;
        const headers=node("tr"),head=node("thead"),body=node("tbody"),table=node("table");
        table.ariaLabel=groupLabel??(group?label(group):"Data table");
        const columnNames=fieldNames(columns,String);
        for(const title of columns){
          const cell=node("th");cell.append(node("span","ap-label-text",columnNames.get(title).name));cell.scope="col";headers.append(cell);
        }
        head.append(headers);
        for(const row of rows){
          const tr=node("tr");
          for(const v of row)tr.append(tableCell(v,depth+1));
          body.append(tr);
        }
        table.append(head,body);
        const scroll=div("table",table),tip=node("small","ap-table-hint","Scroll sideways to see more columns.");
        scroll.tabIndex=0;scroll.role="region";
        tip.id="table-hint-"+id();tip.hidden=true;
        const wrap=div("table-wrap",scroll,tip);
        // Column count is not a measure of overflow. The panel can resize,
        // use larger text, or be docked inside a narrower conversation.
        // Showing the hint resizes the enclosing message. Let its own
        // resize observer finish before changing that layout.
        let hintFrame;
        const observer=new ResizeObserver(()=>{
          if(hintFrame!==undefined)return;
          hintFrame=requestAnimationFrame(()=>{
            hintFrame=undefined;
            if(!wrap.isConnected){observer.disconnect();return;}
            const clipped=scroll.clientWidth>0&&scroll.scrollWidth>scroll.clientWidth+1;
            if(tip.hidden===!clipped)return;
            tip.hidden=!clipped;
            if(clipped)scroll.setAttribute("aria-describedby",tip.id);
            else scroll.removeAttribute("aria-describedby");
          });
        });
        observer.observe(scroll);observer.observe(table);
        return wrap;
      }
    }
    if(array){
      const records=value.some(v=>v&&typeof v==="object");
      const ordered=!inArray&&value.length>=4&&value.length<=64&&entries.length===value.length&&value.every(Number.isFinite);
      const list=node(ordered?"ol":"ul",records?"ap-records":"ap-items");
      const articles=records&&depth<5&&value.every(titled);
      const titles=new Map();
      if(articles){
        list.classList.add("ap-articles");
        for(const item of value){
          const key=titleKey(item);
          titles.set(key,(titles.get(key)||0)+1);
        }
      }
      for(const [i,item] of value.entries()){
        const steps=group?actions.filter(a=>a.group===group&&a.row===i):[];
        const row=node("li");
        if(articles&&Object.keys(item).length<=remaining)
          reading(row,item,depth+1,steps,titles.get(titleKey(item))>1?i+1:0);
        else row.append(render(item,depth+1,true,null,steps));
        addChoices(row,steps);
        // Keep the list marker in the inherited reading direction while
        // resolving the authored scalar text independently.
        if(!ordered&&!records&&row.childNodes.length===1&&row.firstChild.nodeType===Node.TEXT_NODE){
          const text=node("span","ap-item-text");text.append(row.firstChild);row.append(text);
        }
        list.append(row);
      }
      return ordered?series(value,list):list;
    }
    const values=node("dl","ap-values"),names=fieldNames(entries.map(([key])=>key));
    for(const [key,item] of entries){
      if(!depth&&result.choices&&Array.isArray(item)&&item.length===result.choices.length&&
        item.every((v,i)=>v===result.choices[i]))continue;
      if(typeof item==="string"&&item.length>=20&&!/\s/.test(item)&&
         choices.some(a=>a.arguments[key]===item||
           /^[a-f0-9]{64}$/i.test(item)&&Object.values(a.arguments).includes(item)))continue;
      if(!depth&&choose&&key==="before"&&typeof item==="string"&&(!item||actions.some(a=>a.arguments.before===item)))continue;
      const detail=node("dd"),fact=names.get(key);
      const time=(!depth||depth===2&&inArray)&&times.has(key)&&timestamp(item);
      detail.append(time?when(item):render(item,depth+1,false,depth===0?key:null,undefined,fact.name));
      const plain=key==="items"&&!fact.exact&&detail.firstElementChild?.classList.contains("ap-articles");
      values.append(node("dt",[plain?"ap-articles-label":"",fact.exact?"ap-exact-key":""].filter(Boolean).join(" "),fact.name),detail);
    }
    return values;
  }
  let values;
  if(titled(data)&&typeof data.body==="string"&&data.body.trim()&&Object.keys(data).length<=remaining){
    values=div("article");
    reading(values,data,0,[]);
  }else{
    // Review and approval can be visible even when Knowledge withholds the article.
    if(knowledgeReceipt&&result.effect==="read"){
      const review=reviewProgress(data),usage=data.citation===""&&releaseUsage(data);
      if(review||usage)body.append(hint(line(sourceKind(data),knownEvidence(data),review||usage)));
      if(usage)body.append(hint("Description and source are unavailable to share."));
    }
    values=render(data);
  }
  if(values.matches?.("dl:empty")&&!actions.length)return body;
  const raw=node("details","ap-json");
  const summary=node("summary","","View JSON");
  summary.dataset.returnKey="view-json";
  raw.append(summary);
  raw.ontoggle=()=>{
    if(raw.open&&!raw.querySelector("pre"))raw.append(node("pre","",JSON.stringify(data,null,2)));
  };
  body.append(values);
  // Names are unique within the rendered result, across nested groups.
  disambiguateLabels([...body.querySelectorAll(".ap-info > summary")]);
  const tables=[...body.querySelectorAll(".ap-table > table")];
  disambiguateLabels(tables,tableContext);
  for(const table of tables)table.parentElement.ariaLabel=table.ariaLabel+" scroll area";
  addChoices(body,actions.filter(a=>a.row==null));
  body.append(raw);
  return body;
}

// Render ordinary object schemas. Omit untouched optional inputs. An enum
// option's value is its index, so false, 0, null and strings stay distinct.
// Inherited constraints are resolved by the exact signed server contract,
// not by guessing from the sibling fields of an unresolved schema.
const referenceApplicators=["$ref","$dynamicRef","$recursiveRef","allOf"];
// Object-wide branches, dynamic/overlapping names and whole-object
// choices are outside the named-property editor's representable shapes.
const objectApplicators=["anyOf","oneOf","not","if","then","else","dependentSchemas","dependentRequired","dependencies",
  "propertyNames","patternProperties","enum","const"];
const hasApplicator=(schema,keys)=>keys.some(key=>Object.hasOwn(schema,key));
function composedInput(schema){
  const pending=[schema];
  while(pending.length){
    const s=pending.pop();
    if(!s||typeof s!=="object")continue;
    if(hasApplicator(s,referenceApplicators))return true;
    // Walk field applicator branches, not unrelated local definitions.
    // Nullable alternatives and conditional schemas can hide a reference.
    for(const key of ["anyOf","oneOf"])if(Array.isArray(s[key]))for(const branch of s[key])pending.push(branch);
    for(const key of ["not","if","then","else"])if(s[key]&&typeof s[key]==="object")pending.push(s[key]);
  }
  return false;
}
function field(schema,required,native,textBytes=0){
  if(!schema||typeof schema!=="object"||composedInput(schema))return;
  const options=(schema.anyOf||schema.oneOf)?.filter(v=>v.type!=="null");
  if(options?.length===1)schema={...schema,...options[0]};
  const type=Array.isArray(schema.type)?schema.type.filter(v=>v!=="null"): [schema.type];
  const kind=type.length===1?type[0]:null;
  // Native forms can provide a display name for each available choice.
  const named=native&&schema.oneOf?.length&&schema.oneOf.every(v=>typeof v.const==="string"&&typeof v.title==="string")?
    schema.oneOf:null;
  const nullableBoolean=!native&&!textBytes&&kind==="boolean"&&Array.isArray(schema.type)&&schema.type.includes("null");
  const choices=schema.enum??(named?named.map(v=>v.const):Object.hasOwn(schema,"const")?[schema.const]:kind==="boolean"?(nullableBoolean?[true,false,null]:[true,false]):null);
  if(Array.isArray(choices)&&choices.length&&choices.every(v=>v===null||exact(v)||["string","boolean","number"].includes(typeof v))){
    const input=node("select");
    input.append(new Option(required?"Choose…":"Use default",""));
    const labels=choices.map((v,i)=>named&&!schema.enum?named[i].title:textBytes&&v===""?"Empty text":native&&kind==="boolean"?display(v):exact(v)?v.rawJSON:String(v));
    const distinct=new Set(labels).size===choices.length;
    // A native option collapses whitespace. Keep the signed value and draft
    // index separate from the label, including the default prompt.
    const entries=labels.map((label,id)=>({
      id,label:memberDisplayName(distinct&&visibleName(label)?label:JSON.stringify(choices[id]))
    }));
    const marks=identitySuffixes(entries,o=>o.label,o=>"Option "+(o.id+1),{reserved:[[-1,input.options[0].label]]});
    for(const {id,label} of entries)input.append(new Option(line(label,marks.get(id)),String(id)));
    const index=choices.length===1&&required?0:choices.findIndex(v=>v===schema.default||
      exact(v)&&exact(schema.default)&&v.rawJSON===schema.default.rawJSON);
    if(index>=0)input.value=String(index);
    const value=()=>input.value===""?undefined:choices[Number(input.value)];
    // A closed native select can clip a distinguishing suffix. Keep the
    // selected text label or lossless numeric value fully readable.
    const exactChoice=choices.some(v=>exact(v)||typeof v==="string")?node("small","ap-detail ap-exact-choice"):null;
    if(exactChoice){
      exactChoice.setAttribute("aria-hidden","true"); // already the select's accessible value
      const sync=()=>{
        const current=value(),raw=exact(current),text=typeof current==="string";
        exactChoice.hidden=!raw&&!text;
        exactChoice.textContent=raw?"Selected exact value: "+current.rawJSON:
          text?"Selected value: "+(input.selectedOptions[0].label||JSON.stringify(current)):"";
      };
      input.addEventListener("input",sync);input.addEventListener("change",sync);sync();
    }
    return {input,value,exactChoice};
  }
  if(!["string","integer","number"].includes(kind))return;
  const input=node("input");
  input.type=kind==="string"?"text":"number";
  if(kind!=="string"){
    input.step=kind==="integer"?"1":"any";
    if(Number.isFinite(schema.minimum))input.min=schema.minimum;
    if(Number.isFinite(schema.maximum))input.max=schema.maximum;
  }
  const wide=kind!=="string"&&exact(schema.default);
  if(wide){
    // The built-in number spinner changes a wide default even at step 1.
    input.type="text";input.inputMode="numeric";
  }
  if(schema.default!=null)input.value=wide?schema.default.rawJSON:String(schema.default);
  // A required string needs the key, not necessarily nonempty text. Preserve
  // an allowed empty value in ordinary schemas and signed cards; blank
  // optional inputs are still omitted. Studio native operations keep their
  // own required-input contract.
  const allowsEmpty=Boolean((textBytes||!native)&&required&&kind==="string"&&(schema.minLength??0)===0);
  const value=()=>input.value===""?(allowsEmpty?"":undefined):kind==="string"?input.value:
    wide?(/^-?(?:0|[1-9]\d*)$/.test(input.value)?JSON.rawJSON(input.value):NaN):input.valueAsNumber;
  input.addEventListener("input",()=>{
    const length=Array.from(input.value).length;
    const v=value();
    input.setCustomValidity(length&&kind!=="string"&&!exact(v)&&
      (!Number.isFinite(v)||unsafe(v)||kind==="integer"&&!Number.isInteger(v)||
       decimalKey(input.value)!==decimalKey(String(v)))?"Enter a number within the supported range.":
      kind==="string"&&length&&length<schema.minLength?"Use at least "+schema.minLength+" characters.":
      kind==="string"&&length>schema.maxLength?"Use at most "+schema.maxLength+" characters.":
      kind==="string"&&textBytes&&new TextEncoder().encode(input.value).length>textBytes?"Use at most "+textBytes+" UTF-8 bytes.":"");
  });
  return {input,value,allowsEmpty};
}
function selectedTarget(choice,app=null,tool=null){
  const target=div("target");
  if(app)target.append(hint(app.name+" · Acting as yourself"),heading(tool.title||label(tool.name)));
  else target.append(node("span","ap-effect",choice.label));
  target.append(node("strong","",choice.target));
  const keys=Object.keys(choice.arguments);
  if(keys.length){
    const raw=node("details","ap-json");
    const title=node("summary","","Selected fields");
    title.dataset.returnKey="selected-fields";
    raw.append(title,node("pre","",JSON.stringify(choice.arguments,null,2)));
    target.append(raw);
  }
  return target;
}
const draft3Schema=schema=>schema.$schema==="http://json-schema.org/draft-03/schema"||schema.$schema==="http://json-schema.org/draft-03/schema#";
function requiredInputs(schema){
  if(!draft3Schema(schema)){
    const keys=schema.required===undefined?[]:Array.isArray(schema.required)?schema.required:null;
    // The named-field editor has no object branch selector, inherited
    // property resolver or conditional required-input state. These object
    // applicators can require inputs that the local properties don't list.
    return !keys||composedInput(schema)||hasApplicator(schema,objectApplicators)||
      keys.some(key=>composedInput(schema.properties?.[key]))?null:keys;
  }
  const properties=Object.entries(schema.properties||{});
  // Draft-03 marks properties as required. References and inheritance can
  // supply different fields; let the SDK and Studio resolve those contracts.
  const unresolved=s=>s&&(Object.hasOwn(s,"$ref")||Object.hasOwn(s,"extends"));
  if((schema.required!==undefined&&typeof schema.required!=="boolean")||unresolved(schema)||hasApplicator(schema,["dependencies","patternProperties","enum"])||
     properties.some(([,s])=>unresolved(s)))return null;
  return properties.filter(([,s])=>s?.required===true).map(([key])=>key);
}
function operationForm(app,tool,draft,submit,choice,interaction,members){
  const schema=tool.inputSchema||{},keys=requiredInputs(schema),required=new Set(keys||[]);
  const form=node("form","ap-form"),controls=[],captions=[];
  form.autocomplete="off";form.onsubmit=e=>e.preventDefault();
  form.append(heading(tool.title||label(tool.name)));
  if(choice)form.append(selectedTarget(choice));
  if(tool.description)form.append(hint(tool.description));
  if(rounded(schema)||rounded(choice?.arguments)){
    form.append(hint("This browser can’t keep the exact digits for this operation. Use the SDK or ask for a text identifier."));
    return {form};
  }
  let supported=!!keys&&schema.type==="object"&&keys.every(k=>Object.hasOwn(schema.properties||{},k));
  for(const [key,s] of keys?Object.entries(schema.properties||{}):[]){
    if(choice&&Object.hasOwn(choice.arguments,key))continue;
    const needed=required.has(key),entry=field(s,needed,app?.native,interaction?800:0);
    const title=s?.title||label(key);
    if(!entry){
      if(needed)supported=false;
      else{
        const notice=hint(""),caption=document.createTextNode(title);
        notice.append(caption," is optional and will be omitted.");
        form.append(notice);captions.push({id:key,caption,title:caption.data});
      }
      continue;
    }
    // Even an empty title owns a text node. Replacing it must never remove
    // the first hint or input from the label.
    const wrap=node("label","ap-field"),caption=document.createTextNode(title),input=entry.input;
    wrap.append(caption);
    if(!needed)wrap.append(node("small","","Optional"));
    else if(entry.allowsEmpty)wrap.append(node("small","",interaction?"Can be blank":"Blank sends empty text"));
    input.required=needed&&!entry.allowsEmpty;input.ariaLabel=title;input.dataset.returnKey="field:"+key;
    if(app?.native&&needed&&key==="confirm"&&s.type==="boolean"){
      input.addEventListener("input",()=>input.setCustomValidity(
        entry.value()===false?"Choose Yes to continue, or go back to leave this unchanged.":""));
    }
    // Capture the control's rendered default before restoring an edit.
    // Clearing a preset can be a valid answer, and restoring it undoes the edit.
    const initial=input.value;
    if(draft.has(key)){
      input.value=draft.get(key);
      input.dispatchEvent(new Event("input"));
    }
    input.oninput=()=>{
      if(input.value===initial)draft.delete(key);
      else draft.set(key,input.value);
    };
    wrap.append(input);
    if(entry.exactChoice)wrap.append(entry.exactChoice);
    if(s.description)wrap.append(node("small","ap-detail",s.description));
    form.append(wrap);
    // Only the native Studio operation path receives a roster callback.
    const picker=app?.native&&tool.native&&members&&s["x-studio-picker"]==="member"&&input.type==="text"?
      memberLookup(input,members):null;
    if(picker){entry.validate=picker.validate;picker.validate();}
    if(picker)form.append(picker.selected,picker.list);
    const control={id:key,entry,caption,title:input.ariaLabel};
    controls.push(control);captions.push(control);
  }
  // Provider and signed-response field titles are not argument keys.
  // Retain the authored title unless a visible collision requires the
  // exact schema key in both the rendered label and AX name. Omitted
  // optional fields are also shown, so distinguish their captions from
  // editable fields without adding them to the actual control list.
  {
    const keys=exactKeyLabels(captions.map(field=>field.id));
    const marks=identitySuffixes(captions,field=>field.title,field=>keys.get(field.id));
    for(const {id,entry,caption,title} of captions){
      const mark=marks.get(id);
      if(!mark)continue;
      const name=authoredDisplayName(title),marker=node("bdi","",mark);
      marker.dir="ltr";
      caption.replaceWith(...(name?[node("bdi","",name)," · "]:[]),marker);
      if(entry)entry.input.ariaLabel=line(name,mark);
    }
  }
  // A named-field editor cannot supply a required minimum number of keys
  // beyond its actual controls and the exact already selected arguments.
  if(!draft3Schema(schema)&&Number.isSafeInteger(schema.minProperties)&&
     new Set([...Object.keys(choice?.arguments||{}),...controls.map(field=>field.id)]).size<schema.minProperties)supported=false;
  if(!supported){
    form.append(hint("This operation needs an input that Studio can’t display yet."));
    return {form};
  }
  const change=app?.native&&tool.effect==="change";
  const run=button(interaction?"Send privately":change?"Review change":app.native?"View privately":"Run privately",null,"ap-primary");
  form.id="app-inputs-"+id();
  run.type="submit";run.setAttribute("form",form.id);
  let responseState;
  if(interaction){
    const to=interaction.author+". Do not enter passwords or secrets.";
    const consent=hint("Your answers go privately to "+to);
    form.append(div("consent",icon("lock"),consent));
    responseState=(again,pending)=>{
      // Re-enabling even the same label after a refusal needs a new press.
      setButtonDestination(run,pending?"pending":again);
      run.disabled=pending;
      if(again){
        run.textContent="Send another privately";
        consent.textContent="This sends a separate response privately to "+to;
      }
    };
    responseState(interaction.again,false);
  }else if(app.native){
    run.dataset.returnKey="native-operation";
    if(!change)form.append(div("consent",icon("lock"),hint("Only you see the details. Studio saves a receipt.")));
    if(tool.fresh&&!change)form.append(hint("Requires a recent sign-in."));
  }else{
    const destination=appSource(app);
    const notice=hint(controls.length?"Only these inputs go to "+destination+". Your chat stays here.":
      "This sends a request with no inputs to "+destination+".");
    form.append(div("consent",icon("lock"),notice));
  }
  form.onsubmit=e=>{
    e.preventDefault();
    const args=Object.assign(Object.create(null),choice?.arguments);
    for(const {id:key,entry} of controls){
      if(entry.validate&&!entry.validate()){entry.input.reportValidity();return;}
      const value=entry.value();
      if(value!==undefined)args[key]=value;
    }
    submit(args,run);
  };
  // Review and confirmation occupy opposite halves of the footer. A rapid
  // second tap in the same place cannot commit a change.
  const actions=change?div("actions",run,hint(tool.fresh?"Requires a recent sign-in.":"Nothing changes until you confirm.")):run;
  return {form,run,actions,responseState};
}
function changeReview(app,tool,args,submit,edit,retry,choice){
  const form=node("form","ap-box");
  form.onsubmit=e=>e.preventDefault();
  form.append(choice?selectedTarget(choice,app,tool):
    div("audience",hint(app.name+" · Acting as yourself"),heading(tool.title||label(tool.name))));
  if(tool.description)form.append(hint(tool.description));
  if(retry)form.append(hint("Studio will check the receipt again before sending the original request."));
  const fields=node("dl","ap-values ap-review");
  for(const [key,value] of Object.entries(args)){
    if(choice&&Object.hasOwn(choice.arguments,key))continue;
    const name=tool.inputSchema.properties[key].title||label(key);
    const text=display(value);
    fields.append(node("dt","",name),node("dd","",text===""?'""':text));
  }
  if(fields.childElementCount)form.append(fields);
  else if(!choice)form.append(hint("This action takes no inputs."));
  if(tool.fresh)form.append(hint("Requires a recent sign-in."));
  const run=button(tool.effect==="read"?"View privately":"Confirm change",()=>submit(args,run),"ap-primary");
  form.id="app-review-"+id();
  run.setAttribute("form",form.id);
  return {form,run,actions:div("actions",button(!retry&&fields.childElementCount?"Edit inputs":"Go back",edit),run)};
}

// One controller per authenticated shell. Closing a view retains only local
// input drafts and in-flight identities. A session change clears them all.
export function createApps(host){
  const frame=div("panel"),top=div("top"),body=div("scroll"),main=div("content");
  const tabs=div("tabs"),bar=div("bar");
  const focusedContact=()=>{
    const row=document.activeElement;
    return frame.contains(row)&&row.matches(".ap-person-result>.ap-row,button[data-contact]")?row:null;
  };
  const contactPane=()=>focusedContact()?.closest(".ap-scroll,.ap-bar");
  const contactScroll=watchReaderScroll({events:frame,focused:focusedContact,
    position:()=>contactPane()?.scrollTop||0,
    limit:()=>{const pane=contactPane();return pane?Math.max(0,pane.scrollHeight-pane.clientHeight):0;},
    accepts:e=>!!contactPane()?.contains(e.target)});
  frame.setAttribute("role","region");frame.ariaLabel="Apps";
  body.append(main);frame.append(top,tabs,body,bar);host.root.replaceChildren(frame);
  // A fixed footer must leave room for the whole focused control, including
  // a wrapped disclosure. Measure from the panel so moving the actions into
  // the form cannot itself create enough apparent room to pin them again.
  let footerFrame,footerFocus;
  const footerMotion=watchReaderScroll({events:body,focused:()=>bar.parentElement===frame&&
    bar.contains(document.activeElement)?document.activeElement:null,position:()=>body.scrollTop,
    limit:()=>Math.max(0,body.scrollHeight-body.clientHeight)});
  const footerLayout=()=>[innerWidth,innerHeight,frame.clientWidth,frame.clientHeight,top.offsetHeight,tabs.offsetHeight,bar.clientHeight,bar.scrollHeight].join("/");
  function rememberFooterFocus(){
    if(movingFocus)return;
    const target=document.activeElement,layout=footerLayout();
    if(bar.parentElement!==frame||!bar.contains(target)){footerFocus=null;return;}
    if(footerFocus?.target===target&&footerFocus.layout!==layout)return;
    footerFocus={target,layout,full:!!elementPlacement(target)?.full};
  }
  function placeFormActions(){
    const box=main.querySelector(".ap-settings");
    const reading=main.querySelector(":scope>.ap-reading");
    if((!box&&!reading)||!frame.clientHeight)return;
    // A reading view that needed a single scrollport keeps its actions in
    // reading order until navigation, including after a pending status changes.
    if(reading&&!box&&bar.parentElement===body)return;
    const room=frame.clientHeight-top.offsetHeight-tabs.offsetHeight-bar.offsetHeight;
    // Measure the reserved row, independent of the space currently
    // available to the scrollable text inside it.
    const controls=main.querySelectorAll(box?
      ".ap-settings summary,[role=status]>.ap-setting-copy,.ap-form :is(input,select,textarea,button)":
      ":scope>button");
    // A fractional field origin can span one more row than its CSS height.
    // At an exact fit an integral scroll offset can clip either edge.
    const footerClips=reading&&Array.from(bar.querySelectorAll("button")).some(el=>
      Math.ceil(el.getBoundingClientRect().height)>bar.clientHeight);
    // A newly resolved form can add its footer below a previously readable
    // refusal while the reader is deliberately at the top. The refusal
    // may fit alone but its position below the installation identity does
    // not. Keep the actions in the existing body reader in that case.
    const refusal=main.querySelector(":scope>.ap-preference-refusal");
    const refusalClips=refusal&&Math.ceil(refusal.getBoundingClientRect().bottom-
      body.getBoundingClientRect().top+body.scrollTop)>room;
    // A plain reference must retain room for a whole line, not just a
    // scrollable sliver between the header and a fitting footer button.
    const referenceClips=reading&&!box&&!controls.length&&body.role==="region"&&
      room<Math.ceil(parseFloat(getComputedStyle(reading).lineHeight));
    const pane=box?.open||footerClips||refusalClips||referenceClips||Array.from(controls).some(el=>Math.ceil(el.getBoundingClientRect().height)>=room)?body:frame;
    const active=document.activeElement,focused=bar.contains(active);
    // Do not reparent controls on a normal press or while reading the
    // footer. A previously fully visible keyboard action that is clipped
    // by the new form layout can move into the same reader without
    // changing its action, draft, or focus.
    const relocate=focused&&(box||referenceClips)&&pane===body&&bar.parentElement===frame&&
      active.matches("button:focus-visible:not(:active)")&&footerFocus?.target===active&&footerFocus.full&&
      footerFocus.layout!==footerLayout()&&!footerMotion.focused()&&
      (referenceClips||!elementPlacement(active)?.full||active.scrollHeight>active.clientHeight+1);
    if(focused&&!relocate)return;
    if(bar.parentElement!==pane){
      if(relocate){
        movingFocus=active;
        try{
          if(pane.moveBefore)pane.moveBefore(bar,null);
          else{
            pane.append(bar);
            if(active.isConnected&&document.activeElement===document.body)active.focus({preventScroll:true});
          }
        }finally{movingFocus=null;}
        footerFocus=null;
        if(document.activeElement===active){
          // A tall label can exceed even the reading aperture: reveal
          // its beginning, leaving the rest to native reader scrolling.
          if(!elementPlacement(active)?.full)revealInPane(active,body);
          followControl(active,body,true);
        }
      }else pane.append(bar);
      controlReader?.resize();
    }
  }
  function scheduleFormLayout(){
    if(footerFrame!==undefined||!main.querySelector(".ap-settings,:scope>.ap-reading"))return;
    footerFrame=requestAnimationFrame(()=>{footerFrame=undefined;placeFormActions();});
  }
  const formSizes=new ResizeObserver(()=>{scheduleFormLayout();followDirectoryReader();});
  let directoryLayout,directoryReader,directorySearchReader,directoryPendingReader;
  const directoryView=v=>v&&!v.author&&["directory","shared","updates"].includes(v.kind);
  const directorySearch=()=>main.querySelector(".ap-search input");
  const directoryTabHeight=()=>tabs.parentElement===body?tabs.offsetHeight:0;
  const directorySizeKey=()=>[frame.clientWidth,frame.clientHeight,top.offsetHeight,tabs.offsetHeight,
    bar.offsetHeight,directorySearch()?.offsetHeight,tabs.parentElement===body].join("/");
  function sampleDirectoryReader(){
    if(!directoryView(current())||directoryLayout!==directorySizeKey()||movingFocus)return;
    const active=document.activeElement;
    directoryReader={element:tabs.contains(active)||body.contains(active)?active:null,
      full:!!elementPlacement(active)?.full,scroll:body.scrollTop,tabHeight:directoryTabHeight()};
  }
  function trackDirectorySearch(input,editing=false){
    directorySearchReader?.reader.close();
    directorySearchReader={input,editing,reader:watchReaderScroll({events:body,
      focused:()=>document.activeElement===input&&directoryView(current())?input:null,
      position:()=>body.scrollTop,limit:()=>Math.max(0,body.scrollHeight-body.clientHeight)})};
  }
  frame.addEventListener("focusin",e=>{
    // Direct entry starts a new choice. A dock change or explicit return
    // preserves the app reader and the control that left with it.
    if(e.target!==movingFocus&&e.target!==restoredOffscreen&&e.target.matches("iframe.ap-view-frame"))
      e.target.contentWindow?.postMessage({jsonrpc:"2.0",method:"ui/notifications/sandbox-focus-reset"},"*");
    if(directoryView(current())&&e.target.matches(".ap-search input:focus-visible")&&e.target!==restoredOffscreen&&e.target!==movingFocus){
      const input=e.target;
      // Keyboard focus can arrive before ResizeObserver sees larger text.
      // Place the tabs in the right pane before exposing the editor.
      followDirectoryReader();
      if(!elementPlacement(input)?.full)revealInPane(input,body);
      trackDirectorySearch(input);
    }
    sampleDirectoryReader();
  });
  frame.addEventListener("focusout",e=>{
    if(e.target===directorySearchReader?.input){
      directorySearchReader.reader.close();directorySearchReader=null;
    }
  });
  // Respect a newer focus, scroll or viewport while Tab is still held.
  let rowTabView,rowTabSize;
  watchFreshTabLanding(frame,{
    start:()=>{
      rowTabView=current();rowTabSize=innerWidth+"/"+innerHeight;
      return !!rowTabView&&valid(origin);
    },
    current:()=>valid(origin)&&rowTabView===current()&&rowTabSize===innerWidth+"/"+innerHeight,
    wheelPort:body,within:target=>body.contains(target),
    accept:target=>target.matches(".ap-row:focus-visible")
  },row=>{
    const placement=elementPlacement(row),title=row.querySelector(".ap-copy strong");
    if(!title||!placement||placement.rect.height<=placement.clip.bottom-placement.clip.top)return;
    const range=new Range();range.selectNodeContents(title);
    const first=[...range.getClientRects()].find(r=>r.width>0&&r.height>0);
    if(first&&(first.top<placement.clip.top-.5||first.bottom>placement.clip.bottom+.5))revealInPane(row,body);
  });
  frame.addEventListener("keyup",e=>{
    if(!e.isTrusted||e.key!=="Tab"||e.target!==directorySearchReader?.input||directorySearchReader.editing)return;
    const {input,reader}=directorySearchReader;
    directorySearchReader=null;
    const moved=reader.snapshot();reader.close();
    // Native Tab can finish its own scroll after focusin. Recheck only
    // this keyboard focus, never a reader who deliberately scrolled away.
    if(!moved&&document.activeElement===input&&directoryView(current())&&!elementPlacement(input)?.full)
      revealInPane(input,body);
  });
  frame.addEventListener("input",e=>{
    if(directoryView(current())&&e.target.matches(".ap-search input")&&e.target===document.activeElement&&!elementPlacement(e.target)?.full)
      revealInPane(e.target,body);
  });
  frame.addEventListener("scroll",sampleDirectoryReader,{capture:true,passive:true});
  function revealDirectoryTab(target){
    const nav=target?.parentElement;
    if(!nav?.matches(".ap-segments")||nav.scrollWidth<=nav.clientWidth)return;
    const r=target.getBoundingClientRect(),box=nav.getBoundingClientRect();
    const left=box.left+nav.clientLeft,right=left+nav.clientWidth;
    const delta=r.left<left?Math.floor(r.left-left):r.right>right?Math.ceil(r.right-right):0;
    if(delta)nav.scrollLeft+=delta;
  }
  function placeDirectoryTabs(v){
    if(tabs.parentElement!==frame)frame.insertBefore(tabs,body);
    directoryReader=null;directoryLayout=null;
    if(directoryView(v))formSizes.observe(frame);
  }
  function followDirectoryReader(){
    if(!directoryView(current())||!frame.clientHeight||!tabs.childElementCount)return;
    const key=directorySizeKey(),input=directorySearch();
    if(directoryLayout===key)return;
    // Choose from the actual available editing aperture, not a fixed screen
    // height. Keep the existing body as the only vertical reader regardless.
    const required=input?.offsetHeight||Math.ceil(parseFloat(getComputedStyle(frame).lineHeight)*1.4);
    const inside=frame.clientHeight-top.offsetHeight-tabs.offsetHeight-bar.offsetHeight<required+2;
    const active=document.activeElement,prior=directoryReader;
    const focused=tabs.contains(active)||body.contains(active)?active:null;
    const visible=focused&&(prior?.element===focused?prior.full:elementPlacement(focused)?.full);
    const before=movingFocus;
    movingFocus=focused;
    try{
      if(tabs.parentElement!==(inside?body:frame)){
        const navigation=tabs.querySelector(".ap-segments"),horizontal=navigation?.scrollLeft||0;
        const position=prior?.scroll||0,oldHeight=prior?.tabHeight||0;
        if(inside)body.prepend(tabs);else frame.insertBefore(tabs,body);
        if(navigation)navigation.scrollLeft=horizontal;
        // A fresh directory starts at its tabs. Only a previously scrolled
        // reader keeps a content-relative offset across a layout change.
        body.scrollTop=position>0?Math.max(0,position+directoryTabHeight()-oldHeight):0;
      }
      if(focused?.isConnected&&document.activeElement===document.body)focused.focus({preventScroll:true});
      if(visible&&document.activeElement===focused&&!elementPlacement(focused)?.full){
        if(body.contains(focused))revealInPane(focused,body);
        if(focused.matches(".ap-segment"))revealDirectoryTab(focused);
      }
    }finally{movingFocus=before;directoryLayout=directorySizeKey();sampleDirectoryReader();}
  }
  const formOpen=new MutationObserver(placeFormActions);
  // Preserve the current reader sample across layout changes, not a
  // stale focus from an earlier footer.
  bar.addEventListener("focusin",()=>{
    if(movingFocus)return;
    footerFocus=null;footerMotion.reset();rememberFooterFocus();
    const target=document.activeElement;
    requestAnimationFrame(()=>{if(document.activeElement===target)rememberFooterFocus();});
  });
  bar.addEventListener("scroll",rememberFooterFocus,{passive:true});
  bar.addEventListener("focusout",()=>{
    if(movingFocus)return;
    footerFocus=null;scheduleFormLayout();
  });
  // Moving a pressed button cancels native Space activation in WebKit.
  // Let the browser finish the press before measuring the footer again.
  bar.addEventListener("keyup",e=>{if(e.key===" ")scheduleFormLayout();});
  bar.addEventListener("pointerup",scheduleFormLayout);
  let controlReader,movingFocus=null,restoredOffscreen=null;
  // Enlarging text can grow a notice or wrap a row inside a fixed-height
  // footer. Keep following the same control until the reader scrolls away.
  const controlSize=new ResizeObserver(()=>controlReader?.resize());
  // Chromium implicitly tabs to a plain scrolling reader; WebKit does not.
  // Offer that stop only while an exact reference has scrollable text.
  const referenceSize=new ResizeObserver(fitReferenceReader);
  function fitReferenceReader(){
    if(body.clientHeight&&body.scrollHeight>body.clientHeight)body.tabIndex=0;
    // Growing the pane must not discard its already focused reader. It
    // leaves the Tab order immediately and drops the marker on real blur.
    else if(document.activeElement===body)body.tabIndex=-1;
    else body.removeAttribute("tabindex");
  }

  function stopControlReader(){
    controlSize.disconnect();
    controlReader?.close();controlReader=null;
  }
  // A replacement can inherit focus without taking over a reader's scroll.
  // The synchronous focusin listeners need the same intent as focus() itself.
  function restoreControlFocus(target,reveal){
    const prior=restoredOffscreen;
    restoredOffscreen=reveal===false?target:null;
    try{target.focus({preventScroll:true});}
    finally{restoredOffscreen=prior;}
  }
  function followControl(target,port,revealOrigin){
    stopControlReader();
    controlReader=ownedReader(target,{port,revealOrigin,current:()=>port.contains(target)});
    controlReader?.follow();
    if(port===bar)controlSize.observe(target.parentElement);
    else if(target.matches(".ap-setting-status"))controlSize.observe(target);
  }
  // A failed access check can replace an open form without navigating.
  // End its observers and pending frame whenever its content is retired.
  let catalogSelectionGuard;
  const catalogRowIdentity=new WeakMap();
  function captureCatalogSelection(){
    const row=document.activeElement,s=document.getSelection(),list=row.parentElement;
    if(!document.hasFocus()||!row.matches(".ap-list > .ap-row")||!main.contains(row)||
       s?.rangeCount!==1||s.isCollapsed||!row.contains(s.anchorNode)||!row.contains(s.focusNode))return;
    const identity=catalogRowIdentity.get(row),key=row.dataset.returnKey;
    if(!identity||!key||[...list.children].filter(e=>e.dataset.returnKey===key).length!==1)return;
    const path=node=>{
      const indices=[];
      while(node!==row){const parent=node.parentNode;if(!parent)return;indices.unshift([...parent.childNodes].indexOf(node));node=parent;}
      return indices;
    };
    const anchor=path(s.anchorNode),focus=path(s.focusNode),text=s.toString();
    if(!anchor||!focus||!text)return;
    return {identity,key,shape:row.cloneNode(true),anchor,focus,a:s.anchorOffset,f:s.focusOffset,text};
  }
  function restoreCatalogSelection(saved,row){
    const s=document.getSelection();
    if(!document.hasFocus()||!s?.isCollapsed||document.activeElement!==row||
       catalogRowIdentity.get(row)!==saved.identity||row.dataset.returnKey!==saved.key||
       [...row.parentElement.children].filter(e=>e.dataset.returnKey===saved.key).length!==1||
       !row.isEqualNode(saved.shape))return;
    const at=path=>path.reduce((node,i)=>node?.childNodes[i],row);
    const a=at(saved.anchor),f=at(saved.focus);
    const valid=(n,o)=>n&&Number.isInteger(o)&&o>=0&&o<=(n.nodeType===Node.TEXT_NODE?n.length:n.childNodes.length);
    if(!valid(a,saved.a)||!valid(f,saved.f))return;
    s.setBaseAndExtent(a,saved.a,f,saved.f);
    if(s.toString()!==saved.text)s.removeAllRanges();
  }
  function replaceContent(...children){
    catalogSelectionGuard?.abort();catalogSelectionGuard=null;
    directorySearchReader?.reader.close();directorySearchReader=null;
    directoryPendingReader?.close();directoryPendingReader=null;
    stopControlReader();
    referenceSize.disconnect();
    body.removeAttribute("tabindex");body.removeAttribute("role");body.removeAttribute("aria-label");
    formSizes.disconnect();
    formOpen.disconnect();
    if(footerFrame!==undefined)cancelAnimationFrame(footerFrame);
    footerFrame=undefined;
    main.replaceChildren(...children);
  }
  frame.addEventListener("focusout",({target})=>{
    if(target===body&&movingFocus!==body&&body.getAttribute("tabindex")==="-1")body.removeAttribute("tabindex");
    if(!movingFocus)stopControlReader();
  });
  bar.addEventListener("focusin",({target})=>{
    // Inline form actions already move with the body.
    if(movingFocus||bar.parentElement!==frame||target===bar)return;
    const parked=target===restoredOffscreen;
    if(parked||target.matches(":focus-visible"))followControl(target,bar,!parked);
  });
  body.addEventListener("focusin",({target,relatedTarget})=>{
    // A form footer can shorten the entire pane, including controls
    // reached above the form while its operations were still loading.
    const reading=main.querySelector(":scope>.ap-reading")&&target.matches("button");
    if(movingFocus||target===body)return;
    const parked=target===restoredOffscreen;
    // A failed saved-result read leaves its exact receipt marker above Retry.
    // New keyboard focus must expose the local retry in a short reader.
    if(!parked&&current()?.kind==="result"&&target.matches(".ap-retry:focus-visible")){
      const placement=elementPlacement(target);
      if(placement&&!placement.full){
        const {rect,clip}=placement;
        if(rect.top<clip.top||rect.height>clip.bottom-clip.top)
          body.scrollTop+=Math.floor(rect.top-clip.top);
        else if(rect.bottom>clip.bottom)body.scrollTop+=Math.ceil(rect.bottom-clip.bottom);
      }
    }
    if(!parked&&(!target.matches(":focus-visible")||
       !reading&&!main.querySelector(".ap-settings,.ap-setting-status")))return;
    // A notice taking focus back from its detail is still the same
    // reading position. Only fresh navigation should reveal it offscreen.
    const returning=relatedTarget instanceof Node&&target.contains(relatedTarget);
    const revealOrigin=parked?false:reading?
      (bar.contains(relatedTarget)?true:undefined):returning?undefined:true;
    followControl(target,body,revealOrigin);
  });
  const stack=[],drafts=new Map(),calls=new Map(),sends=new Map(),votes=new Map();
  const cards=new Map(),contactChecks=new WeakMap(),questions=new Map();
  let readOrder=0;
  const questionRead=host.questionRead||(()=>++readOrder);
  let receiptReader;
  function releaseReceiptReader(job){
    if(!receiptReader||job&&receiptReader.job!==job)return;
    receiptReader.reader.close();receiptReader=null;
  }
  let session=0,serial=0,pinRead=0,accessRead=0,origin,expanded=false,timer,pruning=false;
  let discovery=false,reloadSearch,settingsChange=0,checking,providerView,matchFocus;
  const installs=new Map(),preferenceGrants=new Map();
  let preferenceOrder=0;
  const preferenceKey=app=>JSON.stringify([app.id,app.revision]);
  const current=()=>stack.at(-1);
  const currentApp=()=>current()?.app||current()?.pinApp;
  const currentSource=o=>!host.current||host.current(o);
  const valid=o=>!document.hidden&&currentSource(o);
  const live=token=>token===serial&&!!current()&&valid(origin);
  const message=e=>e?.status>=400&&e.status<500?e.message:"Couldn’t load this right now. Check your connection and try again.";
  const definite=e=>e?.status>=400&&e.status<500&&e.status!==408;
  const scoped=(app,tool)=>[app.id,app.revision,tool.name,tool.version];
  function recoverFocus(control){
    if(document.activeElement===document.body&&control?.isConnected&&!document.hidden)
      control.focus({preventScroll:true});
  }
  // A short pane may not fit both the control and its scroll margins.
  // Move just this pane, and only far enough to uncover the control.
  function revealInPane(control,pane){
    if(!pane||!control.getClientRects().length)return;
    const rect=control.getBoundingClientRect(),box=pane.getBoundingClientRect();
    const top=box.top+pane.clientTop,bottom=top+pane.clientHeight;
    if(rect.top<top||rect.height>pane.clientHeight)pane.scrollTop+=Math.floor(rect.top-top);
    else if(rect.bottom>bottom)pane.scrollTop+=Math.ceil(rect.bottom-bottom);
  }
  const responseDirty=answer=>!!(answer?.draft?.size&&!answer.sending);
  function retireResponse(answer){
    if(answer){answer.draft?.clear();delete answer.draft;delete answer.refusal;}
  }
  function dropResponse(view){
    retireResponse(view?.responseDraft);
    if(view)delete view.responseDraft;
  }
  function stopMatchFocus(){matchFocus?.finish();}
  function watchMatchFocus(control,allowed=true){
    stopMatchFocus();
    const guard=new AbortController(),prior=document.activeElement;
    let owned=allowed&&(prior===control||prior===document.body||prior===host.root);
    const abandon=()=>{owned=false;};
    if(owned){
      prior?.addEventListener("blur",abandon,{once:true,signal:guard.signal});
      document.addEventListener("focusin",e=>{if(e.target!==prior)abandon();},{signal:guard.signal});
    }
    const opening={
      owned:()=>owned&&!guard.signal.aborted&&document.activeElement===prior,
      finish:()=>{guard.abort();if(matchFocus===opening)matchFocus=null;}
    };
    return matchFocus=opening;
  }
  function close(){
    if(!stack.length)return;
    stack.forEach(dropResponse);
    stopMatchFocus();stopProvider();
    finishCheck(true);
    serial++;clearTimeout(timer);stack.length=0;origin=null;reloadSearch=null;
    document.removeEventListener("visibilitychange",visibility);
    replaceContent();top.replaceChildren();tabs.replaceChildren();bar.replaceChildren();host.hide();
  }
  function clear(){
    session++;pinRead++;discovery=false;close();
    releaseReceiptReader();installs.clear();preferenceGrants.clear();
    for(const map of [drafts,calls,sends,votes])map.clear();
    for(const slot of cards.keys())slot.replaceChildren();
    cards.clear();questions.clear();
  }
  function resize(){
    expanded=!expanded;
    frame.classList.toggle("ap-wide",expanded);
    host.show(expanded);
    const b=top.querySelector(".ap-size");
    b.title=b.ariaLabel=expanded?"Return to panel":"Expand app";
    b.replaceChildren(icon(expanded?"restore":"expand"));
  }
  function launch(view,launcher,previous=null){
    const next=host.origin(launcher);
    if(!valid(next)||!canDiscard())return;
    origin=next;
    finishCheck(true);
    stack.forEach(dropResponse);stack.length=0;expanded=false;frame.classList.remove("ap-wide");
    host.show(false,launcher);
    document.addEventListener("visibilitychange",visibility);
    if(previous){stack.push(...previous,view);host.root.focus({preventScroll:true});paint(true);}
    else push(view);
  }
  const waitingReaders=new WeakMap();
  function remember(){
    const v=current();
    if(!v)return;
    // A newer authorization can replace an earlier one while the heading
    // still owns focus. Keep the saved reader instead of saving the spinner.
    if(main.childElementCount===1&&waitingReaders.get(main.firstElementChild)?.reveal())return;
    v.scroll=body.scrollTop;
    v.footerScroll=bar.parentElement===frame&&bar.contains(document.activeElement)?bar.scrollTop:null;
    if(directoryView(v)){v.tabScroll=tabs.querySelector(".ap-segments")?.scrollLeft||0;v.directoryTabHeight=directoryTabHeight();}
    v.jsonOpen=!!main.querySelector(".ap-json[open]");
    const focus=document.activeElement;
    v.focus=frame.contains(focus)?focus.dataset.returnKey:null;
    v.destinationScroll=v.focus&&v.kind==="preview"&&focus.matches(".ap-destination")?focus.scrollTop:null;
    // A short sharing review has an outer viewport as well as its local
    // destination reader. Save it only for that exact reviewed control.
    v.previewFrameScroll=v.destinationScroll!=null?frame.scrollTop:null;
    const reviewed=v.kind==="preview"&&bar.querySelector(".ap-destination")?.dataset.returnKey;
    // The initial heading or a header command can remain focused while
    // the user wheels into the preview. Do not confuse that parked focus
    // with a new header visit.
    const headerControl=reviewed&&(focus===top.querySelector(".ap-heading")?"heading":focus.dataset.panelControl);
    v.previewHeaderReader=reviewed&&top.contains(focus)&&headerControl&&frame.scrollTop>0&&!elementPlacement(focus)?.full?
      {control:headerControl,reviewed,scroll:frame.scrollTop}:null;
    v.detailsOpen=!!v.focus&&focus.matches(".ap-info > summary")&&focus.parentElement.open;
    v.focusVisible=!!v.focus&&!!elementPlacement(focus)?.full;
    v.caret=v.focus&&focus.selectionStart!=null?[focus.selectionStart,focus.selectionEnd,focus.selectionDirection]:null;
  }
  function push(view,replace=false,focus){
    if(replace)dropResponse(stack.pop());
    else remember();
    stack.push(view);paint(Boolean(view.scroll||view.tabScroll),focus??(stack.length===1||host.root.contains(document.activeElement)||document.activeElement===document.body));
  }
  function back(){
    if(!canDiscard())return;
    if(stack.length<2)return close();
    const from=stack.pop();dropResponse(from);
    // A provider view checks its own operation. Its prior page can still
    // hold old preferences, even the opposite value of Enabled.
    if(from.kind==="provider"&&current()?.app?.id){
      const page=current();
      page.checkReturn=true;
      // The operation can finish and release its lock while the catalog
      // or form reloads. Keep its receipt on this return path only.
      page.returned=from.submission;
    }
    paint(true);
  }
  function escape(){
    if(!current())return false;
    if(expanded)resize();
    else back();
    return true;
  }
  function visibility(){
    if(document.hidden){
      stopMatchFocus();stopProvider();
      if(current()?.kind==="provider")current().opened=false;
      remember();serial++;clearTimeout(timer);reloadSearch=null;replaceContent();tabs.replaceChildren();bar.replaceChildren();return;
    }
    if(valid(origin))refresh();
    else close();
  }
  function finishCheck(abandoned=false){
    if(!checking)return;
    // A new opening must neither wait for a previous catalog request nor
    // apply its reply, even when the user reopens the same installation.
    if(abandoned)accessRead++;
    checking.finish();checking=null;
  }
  async function refresh(revision,refreshPins=false,app=current()?.app){
    // Concurrent snapshots replace one another. A private response waits for
    // the newest check, even when an older request has not finished yet.
    const change=++accessRead,before=pinRead;
    if(!checking){
      let finish;
      const settled=new Promise(resolve=>{finish=resolve;});
      checking={settled,finish,app};
    }
    try{
      const read=checkAccess(revision,change,app);
      // A targeted catalog read already refreshes the navigation pins.
      if(refreshPins&&before===pinRead)catalog().catch(()=>{});
      await read;
    }finally{
      if(change===accessRead)finishCheck();
    }
  }
  async function currentAccess(token,recheck=false){
    // A preference can check a shared detail’s current Pin in place.
    // Workspace refreshes still reauthorize the event before showing it.
    if(recheck)refresh(undefined,true,currentApp());
    // A newer snapshot may supersede a preference readback as well as a
    // private result. Neither should settle from an obsolete response.
    while(checking&&live(token))await checking.settled;
  }
  async function checkAccess(revision,change,app){
    let v=current();
    if(!live(serial))return;
    if(v.kind==="provider"){
      const token=serial;
      if(!v.opened&&!v.submission){
        if(!main.childElementCount)providerStopped(v,"Open the interactive view again to continue.",true);
        return;
      }
      if(!v.opened&&!main.childElementCount)
        main.append(showProgress(hint(""),"Checking access…","Still checking. Your request won’t be sent again."));
      try{
        const check=await host.api({action:"view_check",...v.ref});
        if(change!==accessRead||!live(token))return;
        if(check?.current!==true)throw Object.assign(Error(),{status:410});
        v.verified=change;
        if(!v.opened)providerReceipt(v);
      }catch(e){
        if(change!==accessRead||!live(token))return;
        if(definite(e)){
          delete v.submission;
          providerStopped(v,"Access changed. Return to Studio for the current item.");
        }else if(v.invite&&providerView&&!calls.get(callKey(v.provider,v.tool))?.pending){
          v.interrupted=change;
          providerView.suspend();
        }else if(v.submission){
          providerStopped(v,"Couldn’t check access. Your request won’t be sent again.");
          bar.append(button("Try again",()=>refresh()));
        }else providerStopped(v,"Couldn’t check access. The view was closed.",true);
      }
      return;
    }
    if(v.kind==="card"&&v.card.mode==="interactive"){
      const token=serial,read=questionRead(),previous=v.card;
      const relevant=()=>change===accessRead&&current()===v&&live(token)&&!superseded(previous,read);
      try{
        const c=await currentCard(previous);
        if(!relevant())return;
        updateInline(previous,c,read);
        refreshQuestion(v,c);
      }catch(e){
        if(!relevant())return;
        if(cardUnavailable(e))updateInline(previous,null,read);
        const owned=ownsQuestionFocus();
        serial++;
        // An unavailable read hides the whole editor. Keep only unsent
        // local inputs through a temporary failure; a current exact
        // projection must authorize their return. A definite refusal
        // or a submitted response still retires the old editor.
        if(definite(e)||!responseDirty(v.responseDraft)){dropResponse(v);delete v.projection;}
        bar.replaceChildren();
        replaceContent(hint(message(e)),button("Try again",()=>refresh(),"ap-retry"));
        if(owned)recoverFocus(top.querySelector(".ap-heading"));
      }
      return;
    }
    // Older servers supply only the workspace revision. It can excuse one
    // matching notification, never a later change back to the same value.
    const applied=v.applied;
    delete v.applied;
    if(!v.viewStamp&&revision&&revision===applied&&main.childElementCount)return;
    // Don't rebuild an active editor (or contact its provider) just because
    // someone voted elsewhere. Recheck installation and access first.
    if(app?.id){
      // Back can move from receipts to the same app during the read.
      // Follow that app object within this opening only.
      const context=origin;
      const relevant=()=>change===accessRead&&origin===context&&currentApp()===app&&live(serial);
      try{
        let next,before;
        do{
          // A delayed pin or follow acknowledgement can overlap a check
          // after a lost response. Settle from a fresh read, never a replay.
          before=settingsChange;
          next=await lookup(app.id);
          if(!relevant())return;
        }while(before!==settingsChange);
        v=current();
        if(next.revision!==app.revision)throw Object.assign(Error("This installation changed. Open it again from Apps."),{status:409});
        const sameAccess=next.enabled===app.enabled&&next.preference_stamp===app.preference_stamp&&
          ["invoke","present","subscribe"].every(key=>next.permissions[key]===app.permissions[key])&&
          next.view_stamp===(v.viewStamp||app.view_stamp);
        // Cards, forms and their review can share the same app object.
        // One current check covers that opening, including the Back stack.
        for(const page of stack)if(page.app===app)page.observed=change;
        Object.assign(app,next,{view_stamp:next.view_stamp,preference_stamp:next.preference_stamp});
        // Pin and Follow can finish independently. Keep a live private
        // answer and an open confirmation in place only under the same grant.
        if(sameAccess&&main.childElementCount&&!(v.fromCard&&!app.enabled)){
          // A transient lookup failure may still own the neutral overview
          // notice. A successful current read makes that explanation stale,
          // but does not reopen the app or restore any previous controls.
          const recovered=v.kind==="app"&&main.querySelector('[data-app-lookup-failed="pending"]');
          if(recovered){
            recovered.dataset.appLookupFailed="recovered";
            recovered.textContent="App lookup is available again. Browse apps to reopen it.";
          }
          syncPreferences(app);
          if(v.kind==="app"||v.kind==="tool"||v.kind==="card"||v.viewStamp)return;
          // A setting change must not repeat a pending or refused read.
          // Only a deliberate retry should replace the current control.
          if(v.receiptRead===serial)return;
        }
        if(!app.enabled||!sameAccess){reloadSearch=null;forget(app);}
        if(v.kind==="tool"){
          // The grant owns the inputs. The submitted request owns its
          // outcome, including a refusal for which there is no receipt.
          const {submission}=v;
          if(submission)return push({kind:"result",title:app.name,app,source:submission.request_id,submission},true);
          if(!app.enabled||!app.permissions.invoke)return back();
        }
      }catch(e){
        if(!relevant())return;
        // A response can move the form to its receipt during the lookup.
        v=current();
        // A transient preference failure leaves the post and retry in place.
        if(v.pinApp&&!definite(e))return;
        delete v.pinApp;
        if(definite(e))forget(app);
        const refusal=v.preferenceRefusal?.token===serial?v.preferenceRefusal.info:null;
        const token=++serial;
        const previous=document.activeElement,follow=document.hasFocus()&&host.root.contains(previous);
        bar.replaceChildren();
        top.querySelectorAll(".ap-pin,.ap-pin+[role=status]").forEach(node=>node.remove());
        const {submission}=v;
        const request=app.native&&(submission||v.kind==="result");
        const notice=status(request&&!definite(e)?
          "Couldn’t check this request. Open My receipts in the app before trying it again.":message(e));
        if(v.kind==="app"&&!v.fromCard&&!definite(e)&&
           main.querySelector(".ap-list,[data-app-lookup-failed]"))notice.dataset.appLookupFailed="pending";
        if(submission?.refusal)notice.textContent=declined;
        if(submission?.pending)submission.resume=error=>{
          if(error&&live(token))notice.textContent=declined;
        };
        replaceContent(notice,button("Browse apps",()=>push({kind:"directory",title:"Apps"},true)));
        if(refusal&&refusal.textContent!==notice.textContent)main.prepend(refusal);
        if(follow&&document.activeElement===document.body){notice.tabIndex=-1;notice.focus();}
        return;
      }
    }
    if(reloadSearch?.())return;
    // An exact Open that has already failed is no longer in flight. A
    // passive revision must not activate its explicit Retry or reopen it.
    if(v.kind==="match"&&v.nativeOpenFailure&&main.childElementCount)return;
    if(main.childElementCount)remember();
    delete v.result;delete v.viewStamp;
    if(v.kind==="match"&&matchFocus){
      const follow=matchFocus.owned();
      // Reauthorize the exact opening under the new access revision, but a
      // background refresh does not make a previously abandoned focus owned.
      if(v.openNative)v.matchFollow=follow;
      return retainMatchFocus(follow,focus=>paint(true,focus));
    }
    // A refused preference follows only this exact opening through its readback.
    const refusal=v.preferenceRefusal?.token===serial?v.preferenceRefusal.info:null;
    delete v.preferenceRefusal;
    if(v.app?.id||v.kind==="match"&&!v.openNative&&
       ["method","solution","note","guide","tool","person"].includes(v.ref?.kind))repaintAccess(refusal);
    else paint(true,true,{catalogSelection:v.kind==="directory"?captureCatalogSelection():null});
  }
  function manageControl(allowed){
    if(!host.owner||current()?.kind!=="directory"||!live(serial))return;
    const old=top.querySelector(".ap-manage");
    if(!allowed){
      const owned=old===document.activeElement;
      old?.remove();
      // The accepted catalog has retired this exact current launcher.
      // Do not let the removal abandon its native keyboard reader.
      if(owned&&document.activeElement===document.body)top.querySelector(".ap-heading")?.focus({preventScroll:true});
      return;
    }
    if(old)return;
    const b=button("Manage",()=>push({kind:"managed",title:"Shared apps"}),"ap-link ap-manage");
    b.dataset.returnKey="manage";b.title="Manage shared apps";
    top.querySelector(".ap-size").before(b);
  }
  async function managed(v,token){
    if(!host.owner)return;
    const saved=v.receipt;
    const [{items},page]=await Promise.all([host.api({action:"managed"}),
      saved&&catalog({query:saved.app}).catch(()=>null)]);
    if(!live(token))return;
    const latest=saved&&items.find(item=>item.id===saved.app);
    if(latest){
      const updated=latest.installed!==saved.installed;
      const text=saved.installed?"Install confirmed.":"Removal confirmed.";
      const box=div("audience",status(text+(updated?" The installation has since changed.":"")),
        heading(latest.name),hint(line(latest.provider,latest.installed?"Installed":"Not installed")));
      main.append(box);
      if(latest.installed&&page?.items.some(a=>a.id===latest.id))box.append(button("Open app",()=>push({
        kind:"app",title:latest.name,app:latest.id}),"ap-link"));
    }
    main.append(hint(items.length?"Choose which apps are available to your workspace. Each person enables their own apps.":
      "No shared apps are available to manage."));
    const list=div("list");
    for(const item of items){
      const job=installs.get(item.id);
      const installed=job?.body.installed??!item.installed;
      const badge=job?(job.pending?"Saving…":"Check request"):item.installed?"Installed":"Not installed";
      const b=row(item.name,line(badge,item.provider,item.id),()=>push({kind:"install",target:item.id,
        installed,title:installed?"Install app":"Remove app"}),item.name);
      b.dataset.returnKey="manage-"+item.id;
      list.append(b);
    }
    main.append(list);
  }

  // Save the exact decision across a lost answer. A later install or removal
  // can change today's state without changing the original receipt.
  async function install(v,token){
    if(!host.owner)return;
    const app=v.target,installed=v.installed,previous=installs.get(app);
    const review=()=>{
      v.changed=true;
      replaceContent(status("This setup changed. Check the current app and review it again."),
        button("Review shared apps",back));
    };
    if(v.changed&&!previous)return review();
    let result;
    try{result=await host.api(previous?{action:"managed"}:{action:"install_preview",app,installed});}
    catch(error){
      if(error?.status!==409)throw error;
      if(live(token))review();
      return;
    }
    if(!live(token))return;
    const item=previous?result.items.find(a=>a.id===app):result.item;
    if(item?.id!==app||(!previous&&(item.installed===installed||result.installed!==installed||!result.preview)))
      return review();
    // A refresh can change the audience without changing its count. Keep the
    // first preview until Back. A pending request already has its exact body.
    if(!previous){
      v.preview??=result.preview;
      if(v.preview!==result.preview)return review();
    }
    const title=authoredDisplayName(item.name)||String(app);
    main.append(div("identity",logo(title),div("copy",node("strong","",title),hint(line(item.provider,app)))));
    if(item.description)main.append(hint(item.description));
    const notice=status(),confirm=button(installed?"Install for workspace":"Remove from workspace",save,installed?"ap-primary":"");
    confirm.dataset.returnKey="confirm-install";
    if(!previous){
      const rights=item.permissions;
      const scope=line(rights.invoke&&"Run privately",rights.present&&"Share results",rights.subscribe&&"Follow updates");
      main.append(div("audience",heading(result.affected+" account"+(result.affected===1?"":"s")+" affected"),
        hint(installed?"Only accounts with access can enable this app. No one is enrolled automatically.":
        "New use stops for everyone. If reinstalled, each account must enable it again.")));
      if(scope)main.append(hint("Allowed by existing grants · "+scope));
    }
    bar.append(confirm,notice);
    function waiting(job){
      const confirmation=host.confirmation?.();
      confirm.disabled=job.pending;
      confirm.textContent=job.pending?"Saving…":"Retry same "+(installed?"install":"removal");
      if(job.pending)notice.textContent="Waiting for confirmation.";
      else if(job.signIn&&confirmation>job.confirmation&&confirmation*1000>Date.now()){
        notice.textContent="The earlier change was not confirmed. Your sign-in is current. Retry to check or finish the original request.";
      }else if(job.signIn){
        const link=node("a","ap-btn ap-link","Confirm with Google");
        link.href="/signin.html?confirm=1";link.target="_blank";link.rel="noopener";
        notice.replaceChildren(link," in a new tab, then retry here.");
      }else notice.textContent="Change unconfirmed. Retry to check or finish the original request.";
      if(!job.pending)recoverFocus(confirm);
    }
    if(previous)waiting(previous);
    async function save(){
      if(!live(token)||confirm.disabled)return;
      const job=installs.get(app)||{body:{action:"install_change",app,installed,preview:v.preview,request_id:id()}};
      if(job.pending||job.body.installed!==installed)return;
      job.confirmation=host.confirmation?.();
      job.pending=true;installs.set(app,job);waiting(job);
      let receipt;
      try{
        ({receipt}=await host.api(job.body));
        if(receipt?.app!==app||receipt.installed!==installed||receipt.request_id!==job.body.request_id)throw Error();
      }catch(error){
        if(installs.get(app)!==job)return;
        job.pending=false;job.signIn=error?.status===428;
        if(definite(error)&&!job.signIn){
          installs.delete(app);
          if(live(token)){
            bar.replaceChildren();review();
            if(error.status!==409)main.firstChild.textContent=message(error);
            recoverFocus(main.querySelector("button"));
          }
        }else if(live(token))waiting(job);
        if(!live(token))refreshManagement(app);
        return;
      }
      if(installs.get(app)!==job)return;
      installs.delete(app);
      if(!installed)forget({id:app});
      if(current()?.kind==="install"&&current().target===app)stack.pop();
      if(current()?.kind==="managed"){
        Object.assign(current(),{receipt,scroll:0,focus:null});
        if(live(serial))paint();
      }else catalog().catch(()=>{});
    }
  }
  function refreshManagement(app){
    if(live(serial)&&(current().kind==="managed"||current().kind==="install"&&current().target===app))paint();
  }

  // Pin and Follow stay mounted as independent settings change. Bind
  // each press to the action shown on that particular control.
  function showPin(pin,app){
    setButtonDestination(pin,!!app.pinned);
    // The changing command name already identifies the available action.
    pin.title=pin.ariaLabel=app.pinned?"Unpin app":"Pin app";
    pin.dataset.panelControl=app.pinned?"unpin":"pin";
  }
  function pinControl(app){
    const pin=toolButton("pin","",()=>preference(app,{pinned:!app.pinned},pin));
    pin.classList.add("ap-pin");showPin(pin,app);
    top.querySelector(".ap-size").before(pin);
  }
  // Size the row for the whole interaction, including a delayed or lost
  // reply. Only the live wording contributes text or an announcement.
  function settingSlot(control,labels,slow){
    const copy=node("span","ap-setting-copy"),value=node("span","ap-setting-value");
    copy.append(value);
    for(const label of labels){
      const size=node("span",label===slow?"still-loading":"");
      size.ariaHidden="true";
      size.dataset.measure=label;
      copy.append(size);
    }
    control.replaceChildren(copy);
    return value;
  }
  function showFollow(follow,app){
    setButtonDestination(follow,!!app.subscribed);
    follow.dataset.returnKey=app.subscribed?"unfollow":"follow";
    const labels=["Follow updates","Unfollow updates"];
    const value=follow.querySelector(".ap-setting-value")||settingSlot(follow,labels);
    const label=app.subscribed?labels[1]:labels[0];
    if(value.textContent!==label)value.textContent=label;
  }
  function followStatus(app,on=app.subscribed){
    return !on?"No longer following.":app.native?
      "Following new changes privately.":"Following shared updates.";
  }
  function updateSettingNotice(note,text,{error=false}={}){
    const focused=note.contains(document.activeElement)&&main.contains(note);
    const visible=focused&&document.hasFocus()&&elementPlacement(note)?.full;
    const value=note.querySelector(".ap-setting-value")||note;
    if(focused&&note!==document.activeElement){
      note.tabIndex=-1;
      note.focus({preventScroll:true});
    }
    // Follow reserves a row even when Settings is closed. For controls
    // without that row, the status itself is the focused reader.
    if(error&&main.contains(note)){
      const detail=value===note?note:node("span","");
      detail.classList.add("ap-setting-detail");
      detail.textContent=text;
      if(detail!==note){
        detail.setAttribute("role","region");
        detail.setAttribute("aria-label","Save error");
        value.replaceChildren(detail);
      }
      // A plain status holds the disabled button's place until the
      // preference settles. A nested explanation is its own reader.
      detail.tabIndex=detail===note?-1:0;
      // Home and End belong to the focused explanation. Its scroll range
      // can change or disappear during a resize without another focus event.
      detail.onkeydown=e=>{
        if(e.defaultPrevented||e.isComposing||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
        if(e.key!=="Home"&&e.key!=="End")return;
        e.preventDefault();
        if(!elementPlacement(detail)?.full)detail.scrollIntoView({block:"center",behavior:"instant"});
        detail.scrollTop=e.key==="Home"?0:detail.scrollHeight;
      };
    }else value.textContent=text;
    if(visible)note.scrollIntoView({block:"nearest",behavior:"instant"});
  }
  function syncPreferences(app){
    const pin=top.querySelector(".ap-pin"),follow=main.querySelector(".ap-follow");
    function refreshNotice(control,text){
      const note=control.nextElementSibling;
      if(control.disabled||note?.getAttribute("role")!=="status")return;
      delete note.dataset.returnKey;
      updateSettingNotice(note,text);
      // Tab retires the keyboard anchor. A pointer press or dock
      // transfer can also blur it, without ending the interaction.
      note.onkeydown=event=>{
        if(event.key!=="Tab"||!event.isTrusted)return;
        requestAnimationFrame(()=>{
          if(!event.defaultPrevented&&note.isConnected&&!note.contains(document.activeElement)&&
            !main.querySelector(":active"))note.remove();
        });
      };
    }
    if(pin){
      if(pin.dataset.panelControl!==(app.pinned?"unpin":"pin"))refreshNotice(pin,app.pinned?"Pinned.":"Unpinned.");
      showPin(pin,app);
    }
    if(follow){
      if(follow.dataset.returnKey!==(app.subscribed?"unfollow":"follow"))refreshNotice(follow,followStatus(app));
      showFollow(follow,app);
    }
  }
  function repaintAccess(refusal){
    // Rebuild only the focus we are replacing. A native Tab may have
    // reached a persistent panel, the chat, or the browser itself.
    const active=document.activeElement;
    const replace=document.hasFocus()&&[top,tabs,main,bar].some(box=>box!==active&&box.contains(active));
    const headerFocus=top.contains(active)?active.dataset.panelControl:null;
    paint(true,replace,{headerFocus,refusal});
  }
  function setPanelHeading(title,v){
    // A saved publication route identifies the author by ID. Resolve its
    // current roster label on Back and on a live rename, without a new read.
    const person=v.author&&host.members?.()?.get(v.author);
    const text=person?"Published by "+memberDisplayName(host.memberLabel?.(v.author,person.name)||person.name):v.title;
    if(title&&title.textContent!==text)title.textContent=title.title=text;
  }
  function paint(returning=false,focus=true,{headerFocus,refusal,catalogSelection}={}){
    stopMatchFocus();stopProvider();
    if(current()?.expired)return back();
    const token=++serial,v=current();
    // An inline Run and a shared post’s Pin belong only to this opening.
    const inlineArgs=v.inlineArgs;
    delete v.inlineArgs;delete v.pinApp;
    if(checking&&checking.app!==v.app)finishCheck(true);
    if(!valid(origin))return;
    // The outgoing heading or button can still own focus until it is detached.
    // Wait for the receipt control, then leave any newly focused input alone.
    const recover=focus&&!returning&&v.kind==="result";
    const followRefusal=focus&&refusal&&refusal.contains(document.activeElement)&&elementPlacement(refusal)?.full;
    clearTimeout(timer);reloadSearch=null;replaceContent();bar.replaceChildren();tabs.replaceChildren();placeDirectoryTabs(v);body.scrollTop=0;
    if(bar.parentElement!==frame)frame.append(bar);
    const title=node("h2","ap-heading");
    title.tabIndex=-1;setPanelHeading(title,v);
    if(v.app?.provider)title.dataset.provider=v.app.provider;
    const size=toolButton(expanded?"restore":"expand",expanded?"Return to panel":"Expand app",resize);
    size.classList.add("ap-size");size.dataset.panelControl="size";
    const previous=toolButton("back","Back",back);previous.dataset.panelControl="back";
    const dismiss=toolButton("close","Close Apps",()=>{if(canDiscard())close();});dismiss.dataset.panelControl="close";
    top.replaceChildren(previous,title,size,dismiss);
    if(v.checkReturn){
      delete v.checkReturn;
      bar.append(showProgress(hint(""),"Checking access…","Still checking access…"));
      refresh();
      return;
    }
    if(v.kind==="tool"){
      // Back may beat a refresh or follow a failed one. Resolve access
      // before restoring even a single field of the previous form.
      v.observed??=accessRead;
      if(v.observed!==accessRead){
        bar.append(showProgress(hint(""),"Checking access…","Still checking access…"));
        refresh();
        return;
      }
    }
    if(v.app?.enabled&&v.kind!=="preview")pinControl(v.app);
    if(focus&&!recover&&(!returning||host.root.contains(document.activeElement)||document.activeElement===document.body)){
      const target=headerFocus&&Array.from(top.querySelectorAll("button[data-panel-control]")).find(b=>!b.disabled&&b.dataset.panelControl===headerFocus);
      (target||title).focus({preventScroll:true});
    }
    // This identifies the selected row, even while its read is pending or fails.
    const receiptMark=v.receiptIdentity&&receiptMarker(v.receiptIdentity);
    if(receiptMark)main.append(receiptMark);
    const loading=hint("");
    // Lists show progress alongside the search field.
    if(!["directory","shared","updates","results"].includes(v.kind))
      main.append(showProgress(loading,"Loading…","Still loading…"));
    // Content is interactive before its final read settles. A new focus
    // or a real scroll (even back to the top) supersedes the saved view.
    const returnReader=returning&&document.activeElement?
      watchFocusedReader(document.activeElement,{port:body,current:()=>live(token),relocating:el=>el===movingFocus}):null;
    // Only this passive catalog read may restore an unchanged native range
    // on its fresh row. A newer gesture or content retirement releases it.
    const selectionGuard=catalogSelection&&document.activeElement===title?new AbortController():null;
    if(selectionGuard){
      catalogSelectionGuard=selectionGuard;
      const abandon=event=>{
        if(event.isTrusted&&(event.type!=="pointermove"||event.buttons))selectionGuard.abort();
      };
      for(const type of ["pointerdown","pointerup","pointermove","keydown","wheel","touchstart","selectstart"])
        document.addEventListener(type,abandon,{capture:true,passive:true,signal:selectionGuard.signal});
    }
    // An overlapping read must not replace the exact parked preview reader
    // with the temporary loading view while that header still owns it.
    const savedHeader=v.kind==="preview"&&v.previewHeaderReader,active=document.activeElement;
    if(returnReader&&(active===title||savedHeader&&top.contains(active)&&active.dataset.panelControl===savedHeader.control))
      waitingReaders.set(loading,returnReader);
    const render={directory:directory,shared:directory,updates:directory,match:matchPage,app:()=>appPage(v,token,refusal,loading),
      tool:()=>toolPage(v,token,inlineArgs,loading),
      results:history,result:receipt,preview:preview,card:detail,provider:providerPage,managed,install};
    Promise.resolve().then(()=>live(token)&&render[v.kind](v,token)).catch(e=>{
      if(!live(token))return;
      // Tools can be offline while local results and consent still work.
      bar.replaceChildren();
      if(v.kind!=="app")replaceContent();
      const checkingReceipt=v.kind==="result"&&v.app.native&&v.source;
      if(receiptMark)main.append(receiptMark);
      else if(checkingReceipt)main.append(heading("Receipt "+receiptRef({request_id:v.source})));
      const notice=checkingReceipt&&!definite(e)?
        "Couldn’t check this receipt. Trying again won’t submit another request.":message(e);
      main.append(hint(notice),button("Try again",()=>paint(),"ap-retry"));
    }).finally(()=>{
      const restore=returnReader?.reveal();
      returnReader?.close();
      const restoreSelection=selectionGuard&&!selectionGuard.signal.aborted;
      selectionGuard?.abort();
      if(catalogSelectionGuard===selectionGuard)catalogSelectionGuard=null;
      if(!live(token))return;
      loading.remove();
      if(recover)recoverFocus(main.querySelector(".ap-retry")||title);
      if(restore){
        // Only reopen the freshly authorized view. Retain no old JSON.
        const details=v.jsonOpen&&main.querySelector(".ap-json");
        if(details){details.open=true;details.ontoggle?.();}
        // A grant can be renewed with the same permissions. Restore only
        // a matching action in the newly authorized panel, before scrolling.
        // A newer native title selection owns this reader too.
        const selection=document.getSelection();
        const readingTitle=selection?.rangeCount===1&&!selection.isCollapsed&&
          title.contains(selection.anchorNode)&&title.contains(selection.focusNode);
        const control=v.focus&&document.activeElement===title&&!readingTitle?
          Array.from(frame.querySelectorAll("[data-return-key]")).find(b=>b.dataset.returnKey===v.focus):null;
        const section=control?.closest(".ap-settings");
        if(section)section.open=true;
        if(v.detailsOpen&&control?.matches(".ap-info > summary"))control.parentElement.open=true;
        const navigation=directoryView(v)?tabs.querySelector(".ap-segments"):null;
        const parkedHeader=v.previewHeaderReader,active=document.activeElement;
        if(parkedHeader&&top.contains(active)&&(parkedHeader.control==="heading"?active===title:active.dataset.panelControl===parkedHeader.control)&&
           bar.querySelector(".ap-destination")?.dataset.returnKey===parkedHeader.reviewed)frame.scrollTop=parkedHeader.scroll;
        // A saved top position includes the tabs, even if they changed parent.
        body.scrollTop=Math.max(0,(v.scroll||0)+(navigation&&v.scroll>0?directoryTabHeight()-(v.directoryTabHeight||0):0));
        if(followRefusal&&!elementPlacement(refusal)?.full)
          refusal.scrollIntoView({block:"nearest",behavior:"instant"});
        if(control&&document.activeElement===title){
          // Focus starts a new reader. Restore its own pane first, and
          // never carry a pinned offset into an inline form action.
          if(v.previewFrameScroll!=null&&control.matches(".ap-destination"))frame.scrollTop=v.previewFrameScroll;
          if(v.footerScroll!=null&&bar.parentElement===frame&&bar.contains(control))bar.scrollTop=v.footerScroll;
          // A resized pane or reordered results can move a visible control
          // past its old offset. Keep a deliberately offscreen focus parked.
          if(v.focusVisible&&!control.matches(":disabled")&&!elementPlacement(control)?.full){
            revealInPane(control,control.closest(".ap-scroll,.ap-bar"));
            if(navigation?.contains(control))revealDirectoryTab(control);
          }
          restoreControlFocus(control,v.focusVisible);
          if(restoreSelection)restoreCatalogSelection(catalogSelection,control);
          if(v.caret&&control.selectionStart!=null)control.setSelectionRange(...v.caret);
          if(document.activeElement===control&&v.destinationScroll!=null&&control.matches(".ap-destination"))control.scrollTop=v.destinationScroll;
        }
      }
    });
  }
  async function catalog(params={}){
    const seq=++pinRead,preferenceAt=preferenceOrder;
    const page=await host.api({action:"catalog",...params});
    if(seq===pinRead){
      // An Enable can commit before its acknowledgment arrives. Only a
      // current catalog dispatched after that explicit input retirement
      // may observe the new enabled lifetime, never an earlier read.
      for(const item of page.items||[]){
        const grant=preferenceGrants.get(preferenceKey(item));
        if(grant&&grant.order<=preferenceAt&&item.enabled===true)grant.accepted=true;
      }
      if(!params.query||"discover" in page)discovery=page.discover===true;
      host.pins?.(page.pins||[]);
      manageControl(page.manage===true);
    }
    return page;
  }
  function open(app=null,launcher,searchOnOpen=false){
    launch(app?{kind:"app",title:app.name||"App",app}:{kind:"directory",title:"Find & apps",searchOnOpen},launcher);
  }
  const findView=author=>({kind:"directory",title:author?"Published references":"Find in Studio",author});
  const find=(launcher,author)=>launch({...findView(author),searchOnOpen:true},launcher);
  const shared=launcher=>launch({kind:"shared",title:"Apps"},launcher);
  function openApp(app,opening){
    const view={kind:"app",title:app.name,app};
    if(opening)return resolvedMatch(view,opening);
    host.rememberApp?.(app);
    push(view);
  }
  function segment(text,value,active,click){
    const b=button(text,click,"ap-segment");
    b.ariaPressed=String(active===value);
    b.dataset.returnKey=value;
    return b;
  }
  // Stable search element. A late or reversed page cannot overwrite a
  // newer query. More appends without resetting the conversation or input.
  function list(v,token,{name,read,item,empty,filters,local=false,distinguish}){
    const out=div("list"),notice=status(),more=button("Show more",event=>retryRead(true,event),"ap-more");
    const search=node("form","ap-search"),input=node("input");
    input.type="search";input.placeholder=input.ariaLabel=name;input.value=v.query||"";
    input.autocomplete="off";input.dataset.returnKey="search";
    search.append(icon("search"),input);
    const filter=filters&&node("select");
    if(filter){
      filter.onchange=()=>{v.filter=filter.value;reset();};
      search.append(filter);filters(filter,input);
    }
    more.hidden=true;main.append(search,out,notice,more);
    let seq=0,next,loaded=0,composing=false,pendingSubmit=null,explicitSearch=null;
    const submitKey=()=>JSON.stringify([v.kind,v.author||"",trimUnicodeWhitespace(v.query||""),v.filter||"all",v.pages||1]);
    const reset=(explicit=false)=>{v.pages=1;load(false,null,explicit);};
    input.oninput=e=>{
      clearTimeout(timer);v.query=input.value;composing=e.isComposing;
      // Local filtering does not issue a replacement read. Keep the first
      // page or Show more response, then apply the latest filter to it.
      if(local){filterRows();return;}
      seq++;explicitSearch=null;
      out.replaceChildren();more.hidden=true;notice.classList.remove("sr");notice.replaceChildren();
      v.pages=1;
      // The result reset can temporarily take away the scroll range needed
      // to expose the editing field. Keep this actual edit's reader until
      // the matching query has supplied its new extent.
      if(e.isTrusted&&directoryView(v)&&document.activeElement===input)
        trackDirectorySearch(input,true);
      if(e.isComposing)return;
      timer=setTimeout(reset,250);
    };
    input.addEventListener("blur",()=>{explicitSearch=null;});
    input.onkeydown=e=>{
      if(e.key==="ArrowDown"&&!e.defaultPrevented&&!e.isComposing&&e.keyCode!==229&&!e.shiftKey&&!e.ctrlKey&&!e.altKey&&!e.metaKey){
        const first=out.querySelector(":scope > :not([hidden])");
        if(first){e.preventDefault();(first.querySelector("button")||first).focus();}
      }
    };
    search.onsubmit=e=>{
      e.preventDefault();
      if(local||composing)return;
      // An explicit Enter can follow the debounce while its first page is
      // still in flight. Do not invalidate that very same current search.
      if(pendingSubmit?.number===seq&&pendingSubmit.key===submitKey()){
        explicitSearch={number:seq,key:submitKey()};return;
      }
      reset(true);
    };
    const filterText=()=>trimUnicodeWhitespace(v.query||"").toLocaleLowerCase();
    function filterRows(complete=false){
      const term=filterText();
      for(const el of out.children)el.hidden=!el.textContent.toLocaleLowerCase().includes(term);
      if(!complete&&(more.disabled||notice.querySelector("button")))return;
      notice.textContent=Array.from(out.children).some(el=>!el.hidden)?"":term?"No matching updates on this page.":empty;
    }
    function retryRead(append,event){
      if(document.activeElement!==event.currentTarget)return load(append);
      const r=event.currentTarget.getBoundingClientRect(),b=body.getBoundingClientRect();
      const park={scroll:body.scrollTop,end:Math.abs(Math.max(0,body.scrollHeight-body.clientHeight)-body.scrollTop)<=1,
        reveal:r.top>=Math.max(0,b.top+body.clientTop)&&
        r.bottom<=Math.min(innerHeight,b.top+body.clientTop+body.clientHeight),guard:new AbortController()};
      if(!notice.textContent)notice.textContent="Loading…";
      notice.tabIndex=-1;notice.focus({preventScroll:true});
      if(document.activeElement!==notice)return load(append);
      // Losing the actual parked control releases ownership, even when the
      // reader clicks non-focusable copy or deliberately returns later.
      notice.addEventListener("blur",()=>{park.moved=true;},{once:true,signal:park.guard.signal});
      park.reader=watchReaderScroll({events:body,focused:()=>!park.moved&&document.activeElement===notice?notice:null,
        position:()=>body.scrollTop,limit:()=>Math.max(0,body.scrollHeight-body.clientHeight)});
      return load(append,park);
    }
    function releasePark(park){park?.reader.close();park?.guard.abort();}
    // An append may invalidate the earlier page while a newer keyboard
    // reader is on one of its rows. Repair only that exact retired focus;
    // the previous paging action cannot reclaim a surviving newer control.
    function retireResultFocus(active,target){
      if(active&&!active.isConnected&&document.hasFocus()&&
         [document.body,host.root].includes(document.activeElement)&&target?.getClientRects().length)
        target.focus({preventScroll:true});
    }
    async function load(append=false,park=null,explicit=false){
      clearTimeout(timer);
      const initial=seq===0&&!append&&!park&&directoryView(v);
      const number=++seq;
      explicitSearch=explicit&&!local?{number,key:submitKey()}:null;
      notice.classList.remove("sr");
      directoryPendingReader?.close();directoryPendingReader=null;
      const pending=initial?watchReaderScroll({events:frame,scrollEvents:body,
        focused:()=>live(token)&&number===seq&&frame.contains(document.activeElement)?document.activeElement:null,
        position:()=>body.scrollTop,limit:()=>Math.max(0,body.scrollHeight-body.clientHeight),
        accepts:e=>body.contains(e.target)}):null;
      if(pending)directoryPendingReader=pending;
      const editor=!append&&!park&&directorySearchReader?.editing&&directorySearchReader.input===input?directorySearchReader:null;
      const editing=()=>editor&&directorySearchReader===editor&&document.activeElement===input;
      // Loading copy and result rows can have different heights. Capture
      // actual current reader motion before each synchronous replacement,
      // not the saved directory offset or an offset from an earlier read.
      const preservePending=()=>{
        const ownsEdit=editing(),owner=pending?.snapshot()||(ownsEdit&&editor.reader.snapshot());
        if((!owner&&!ownsEdit)||tabs.parentElement!==body)return ()=>{};
        const offset=owner?body.scrollTop:0;
        return ()=>{
          if(!live(token)||number!==seq||tabs.parentElement!==body)return;
          if(owner){
            if((pending&&directoryPendingReader===pending||ownsEdit&&editing())&&
               document.activeElement===owner&&body.scrollTop!==offset)body.scrollTop=offset;
          }else if(ownsEdit&&editing()&&!editor.reader.focused()&&!elementPlacement(input)?.full)
            revealInPane(input,body);
        };
      };
      if(!append){out.replaceChildren();next=0;loaded=0;more.hidden=true;}
      const error=!local&&appQueryError(v.query);
      if(error){
        notice.textContent=error;releasePark(park);
        if(directoryPendingReader===pending){pending?.close();directoryPendingReader=null;}
        if(number===seq&&editor&&directorySearchReader===editor){editor.reader.close();directorySearchReader=null;}return;
      }
      pendingSubmit=!local&&!append&&(v.pages||1)===1?{number,key:submitKey()}:null;
      more.disabled=true;
      const paneLayout=()=>[innerWidth,innerHeight,body.clientWidth,body.clientHeight].join(":");
      const paneLimit=()=>Math.max(0,body.scrollHeight-body.clientHeight);
      const placeProgress=()=>{
        if(!park)return;
        // Replacing the action can leave the loading line clipped. Record
        // our own scroll adjustment before watching for the reader's moves.
        if(park.reveal&&!park.moved&&document.activeElement===notice&&live(token)&&number===seq){
          // An explicit Retry at the end owns that reading boundary.
          if(park.end){const limit=paneLimit();if(body.scrollTop!==limit)body.scrollTop=limit;}
          else revealInPane(notice,body);
        }
        park.pending=body.scrollTop;park.layout=paneLayout();park.reader.reset();
      };
      const rememberScroll=()=>{
        if(!park)return;
        // Reflow can move the focused loading line even before the resize
        // event. A reader who has not moved still owns that same line.
        const scroll=body.scrollTop,layout=paneLayout(),moved=park.reader.snapshot()===notice;
        if(layout!==park.layout&&park.reveal&&!park.moved&&!moved&&document.activeElement===notice){
          placeProgress();
          return;
        }
        if(moved||scroll!==park.pending)park.reveal=false;
        if(!park.reveal&&(moved||scroll!==park.pending))park.scroll=scroll;
        park.pending=scroll;park.layout=layout;
      };
      const restoreLoading=preservePending();
      progressInStatus(notice,"Loading…","Still loading results…",update=>{
        const restore=preservePending();
        rememberScroll();update();placeProgress();restore();
      });
      placeProgress();restoreLoading();
      if(park){
        const options={passive:true,signal:park.guard.signal};
        window.addEventListener("resize",()=>{
          if(paneLayout()!==park.layout)rememberScroll();
        },options);
        // Sample same-size raw scrolling before a later resize can clamp
        // away the evidence of the reader's chosen offset.
        body.addEventListener("scroll",()=>{
          if(paneLayout()===park.layout&&body.scrollTop!==park.pending)rememberScroll();
        },options);
      }
      const prior=out.childElementCount,move=append&&document.activeElement===more;
      try{
        do{
          const page=await read(next);
          if(!live(token)||number!==seq)return;
          const restore=preservePending();
          try{
            rememberScroll();
            if(filter)filters(filter,input);
            if(page.restart){
              const active=out.contains(document.activeElement)?document.activeElement:null;
              out.replaceChildren();more.hidden=true;
              notice.replaceChildren("Search order changed. ",button("Start from the first page",event=>{v.pages=1;retryRead(false,event);},"ap-link"));
              retireResultFocus(active,notice.querySelector("button"));
              return;
            }
            // A later page can be slow or fail. Never flash unrelated rows
            // while rebuilding already loaded pages after a live update.
            const term=local&&filterText();
            for(const data of page.items){
              const el=item(data);
              el.dataset.returnKey||=String(data.id??data.event??data.request_id??data.name);
              if(term)el.hidden=!el.textContent.toLocaleLowerCase().includes(term);
              out.append(el);
            }
            distinguish?.(out);
            next=local?(page.more?page.after:null):page.next;
            loaded++;
            // A focused retry rebuilding several pages must retain its visible
            // loading status until the terminal page or a newer focus choice.
            const rebuilding=park&&!park.moved&&document.activeElement===notice&&!append&&next!=null&&loaded<(v.pages||1);
            if(rebuilding)placeProgress();
            else{
              if(!local)notice.textContent=page.truncated&&page.next==null?"Try a more specific search for other matches.":page.prompt||"";
              if(page.warming||page.partial){
                const retry=button("Search again",()=>{input.focus();reset();},"ap-link");
                notice.replaceChildren(page.warming?"Text results only while more matches load. ":
                  "Some matches by meaning are still unavailable. ",retry);
              }
            }
          }finally{restore();}
        }while(!append&&next!=null&&loaded<(v.pages||1));
        const restore=preservePending();
        v.pages=loaded;
        more.hidden=next==null;
        if(!out.childElementCount&&!notice.textContent)notice.textContent=v.query?"No matches. Try a different search.":empty;
        if(local)filterRows(true);
        // A plain nonempty search leaves the stable live status blank.
        // Report only the still-owned explicit query, with no visible
        // duplicate and no replacement of partial/empty/error guidance.
        if(!local&&!append&&explicitSearch?.number===number&&explicitSearch.key===submitKey()&&
           document.activeElement===input&&document.hasFocus()&&trimUnicodeWhitespace(v.query||"")&&
           out.childElementCount&&!notice.textContent){
          const count=out.childElementCount;
          notice.classList.add("sr");
          notice.textContent=count+" matching result"+(count===1?"":"s")+" on this page.";
        }
        restore();
        if(move&&[more,document.body].includes(document.activeElement)){
          const first=Array.from(out.children).slice(prior).find(el=>!el.hidden);
          (first?.querySelector("button")||first||(more.hidden?input:more)).focus();
        }
      }catch(e){
        if(!live(token)||number!==seq)return;
        const restore=preservePending();
        rememberScroll();
        const retire=filter&&definite(e)||v.kind==="shared"&&[401,403].includes(e?.status)||
          v.kind==="results"&&[401,403,409].includes(e?.status);
        const active=retire&&out.contains(document.activeElement)?document.activeElement:null;
        if(retire){out.replaceChildren();more.hidden=true;v.pages=1;append=false;}
        notice.replaceChildren(message(e)+" ",button("Try again",event=>retryRead(append,event),"ap-link"));
        retireResultFocus(active,notice.querySelector("button"));
        restore();
      }finally{
        if(pendingSubmit?.number===number)pendingSubmit=null;
        if(directoryPendingReader===pending){pending?.close();directoryPendingReader=null;}
        if(number===seq&&editor&&directorySearchReader===editor){editor.reader.close();directorySearchReader=null;}
        if(number===seq)more.disabled=false;
        if(park){
          releasePark(park);
          if(live(token)&&number===seq&&!park.moved&&[notice,document.body].includes(document.activeElement)){
            const first=Array.from(out.children).slice(prior).find(el=>!el.hidden);
            const target=notice.querySelector("button")||first?.querySelector("button")||first||(more.hidden?input:more);
            target.focus({preventScroll:true});
            if(park.reveal){
              target.scrollIntoView({block:"nearest",behavior:"instant"});
              // Scroll padding may not fit beside a tall row. Leave the row
              // itself readable in the pane, or show its start if oversized.
              if(document.activeElement===target)revealInPane(target,body);
            }else if(body.scrollTop!==park.scroll)body.scrollTop=park.scroll;
          }
        }
      }
    }
    // A snapshot can arrive between keystrokes. Retain this actual input,
    // including its composition and selection, while replacing stale rows.
    let reloadReturn;
    reloadSearch=()=>{
      if(!live(token))return false;
      if(reloadReturn&&document.activeElement===top.querySelector(".ap-heading")){
        reloadReturn();
        return true;
      }
      if(!search.contains(document.activeElement))return false;
      if(local||!composing)load();
      return true;
    };
    if(v.kind!=="directory"||!v.focus)return load();
    // Another snapshot can arrive while the heading holds focus. Keep the
    // same reader and selection guard until the newest list read settles.
    return new Promise((resolve,reject)=>{
      let latest;
      reloadReturn=()=>{
        const read=latest=load();
        read.then(()=>{if(read===latest){reloadReturn=null;resolve();}},reject);
      };
      reloadReturn();
    });
  }
  // The same field browses the catalog until Studio advertises discovery.
  // Followed, enabled and pinned remain personal filters on apps alone.
  function browse(v,token){
    const referenceLabels=new WeakMap();
    function distinguishReferences(out){
      const rows=[...out.children].filter(el=>referenceLabels.has(el)).map(el=>({el,...referenceLabels.get(el)}));
      // The source label and title wrap in full. Summary and usage lines
      // are previews that can both be clipped, so compare the unclipped
      // caption and the full accessible name independently.
      const context=row=>row.parts.slice(0,2);
      const marks=identitySuffixes(rows,row=>context(row).join(" "),row=>"Reference "+row.id,{
        labels:(row,mark)=>[[...context(row),mark].filter(Boolean).join(" "),
          [...row.parts,mark].filter(Boolean).join(" ")]
      });
      for(const {el,id} of rows){
        const copy=el.querySelector(".ap-copy"),old=copy.querySelector(".ap-find-reference"),mark=marks.get(id);
        if(mark){
          if(old){if(old.textContent!==mark)old.textContent=mark;}
          else{const marker=node("bdi","ap-kind ap-find-reference",mark);marker.dir="ltr";copy.append(marker);}
        }else old?.remove();
      }
    }
    const options=["enabled","pinned","subscribed"];
    const authorKinds=["method","tool","note"];
    function filters(filter,input){
      if(filter.dataset.find===String(discovery))return;
      filter.dataset.find=String(discovery);
      const types=host.owner?Object.keys(findKinds):["people","apps","operations"];
      const keys=v.author?["all","tools","knowledge"]:["all",...(discovery?types:[]),...options];
      filter.replaceChildren(...keys.map(key=>new Option(findLabel(key),key)));
      if(!keys.includes(v.filter))v.filter="all";
      filter.value=v.filter;
      filter.ariaLabel=discovery?"Filter results":"Filter apps";
      input.placeholder=input.ariaLabel=v.author?"Search published references":discovery?"Find in Studio":"Search apps";
    }
    // Returning to discovery can skip the catalog read that grants Manage.
    if(host.owner&&discovery&&(v.query||findKinds[v.filter]))catalog().catch(()=>{});
    function find(query,filter,cursor){
      const kinds=v.author?authorKinds.filter(kind=>!findKinds[filter]||findKinds[filter].includes(kind)):findKinds[filter];
      const request={action:"discover",query,cursor,...(v.author?{author:v.author}:{})};
      if(kinds)request.kinds=kinds;
      return host.api(request);
    }
    async function read(cursor){
      const query=trimUnicodeWhitespace(v.query||""),filter=v.filter||"all";
      if(v.author)return find(query,filter,cursor);
      if(discovery&&!options.includes(filter)){
        if(query)return find(query,filter,cursor);
        if(filter!=="all"&&filter!=="apps")
          return {items:[],next:null,prompt:"Type a word or name to search "+findLabel(filter).toLowerCase()+"."};
      }
      const result=await catalog({cursor,query,filter:options.includes(filter)?filter:"all"});
      // The first catalog may finish while someone is already typing.
      if(live(token)&&discovery&&query&&filter==="all"&&!appQueryError(v.query)&&query===trimUnicodeWhitespace(v.query||"")&&v.filter===filter)
        return find(query,filter,0);
      if(!query&&!result.items.length&&result.next==null&&!result.prompt){
        if(options.includes(filter))return {...result,prompt:{
          enabled:"No enabled apps.",pinned:"No pinned apps.",subscribed:"No subscribed apps."
        }[filter]};
        if(discovery&&filter==="all")
          return {...result,prompt:host.owner?"Find people, tools, skills or notes in Studio.":"Search for people in Studio."};
        return {...result,prompt:"No apps available here."};
      }
      return result;
    }
    function item(hit){
      if(!hit.kind){
        // Installation and enabled state identify the actual opening.
        // Only the description is a lossy preview.
        const entry=row(hit.name,line(appSource(hit),appPreference(hit)),()=>openApp(hit),hit.name,{selectable:true});
        entry.dataset.returnKey=JSON.stringify(["catalog",hit.id]);
        if(typeof hit.id==="string"&&hit.id&&typeof hit.revision==="string"&&hit.revision)
          catalogRowIdentity.set(entry,JSON.stringify([hit.id,hit.revision]));
        const copy=entry.querySelector(".ap-copy");
        copy.querySelector("small").classList.add("ap-catalog-source");
        if(hit.description)copy.append(node("small","",hit.description));
        return entry;
      }
      const {kind,id,app,revision,operation,version}=hit;
      const ref={kind,id,app,revision,operation,version};
      // Native results already show the exact source and description. An
      // explicit Open needs no intermediate duplicate detail. Remote metadata
      // still requires the separate deliberate Open on its source detail.
      const openNative=hit.native===true&&(kind==="app"||kind==="operation"&&hit.enabled===true);
      const result=row(referenceTitle(hit),hit.kind==="operation"&&hit.description===hit.name?"":hit.description,
        ()=>push({kind:"match",title:openNative?hit.title:sourceKind(hit),ref,openNative,
          referenceIdentity:result.querySelector(".ap-find-reference")?.textContent}));
      result.dataset.returnKey=JSON.stringify([kind,id]);
      result.querySelector(".ap-copy").prepend(node("span","ap-kind",sourceLabel(hit,{opening:openNative})));
      const counts=hit.kind==="tool"&&hit.release?line(hit.version&&"Revision "+hit.version,releaseUsage(hit)):
        Number.isInteger(hit.checks)&&Number.isInteger(hit.uses)&&operatorGroupEvidence(hit.checks,hit.uses);
      if(counts)result.querySelector(".ap-copy").append(node("small","",counts));
      // Published Knowledge references already have readable exact keys.
      // Distinguish matching list captions without exposing opaque IDs.
      if(["method","solution","note","guide","tool"].includes(kind)&&hit.reference===id){
        result.classList.add("ap-reference-row");
        referenceLabels.set(result,{id,parts:[...result.querySelector(".ap-copy").children].map(el=>el.textContent)});
      }
      if(kind!=="person")return result;
      const contact=contactAction(id,token,{ref,labelNode:result.querySelector("strong")});
      return contact.length?div("person-result",result,...contact):result;
    }
    const ready=list(v,token,{name:"Find in Studio",filters,read,item,distinguish:distinguishReferences,empty:v.author?"No published references found.":"No apps available here."});

    if(v.searchOnOpen&&live(token)){
      delete v.searchOnOpen;
      const input=main.querySelector(".ap-search input");
      input?.focus({preventScroll:true});
      if(input&&document.activeElement===input&&!elementPlacement(input)?.full)
        revealInPane(input,body);
    }
    return ready;
  }
  function directory(v,token){
    if(v.author){
      const everything=button("Find everything",()=>push({kind:"directory",title:"Find in Studio",searchOnOpen:true}),"ap-link");
      everything.dataset.returnKey="find-everything";
      main.append(everything);
      return browse(v,token);
    }
    const nav=div("segments");
    nav.addEventListener("focusin",e=>{
      if(e.target!==movingFocus&&e.target!==restoredOffscreen&&e.target.matches(".ap-segment"))revealDirectoryTab(e.target);
    });
    const pages=[["directory","Browse"],["updates","Updates"]];
    if(origin.destination)pages.splice(1,0,["shared","Shared"]);
    for(const [key,title] of pages)nav.append(segment(title,key,v.kind,()=>{
      if(v.kind===key)return;
      const views=v.views||{};
      views[v.kind]={query:v.query,filter:v.filter,pages:v.pages,scroll:body.scrollTop,tabScroll:nav.scrollLeft,directoryTabHeight:directoryTabHeight()};
      push({kind:key,title:key==="directory"?"Find & apps":"Apps",views,tabScroll:nav.scrollLeft,...views[key],tabSwitch:true},true);
    }));
    tabs.append(nav);
    // Restore the strip before starting the read; later reader motion owns
    // its position even if a result is still loading.
    nav.scrollLeft=v.tabScroll||0;
    if(v.tabSwitch){delete v.tabSwitch;revealDirectoryTab(nav.querySelector('[aria-pressed="true"]'));}
    const follow=ready=>{for(const el of [frame,top,tabs,bar,directorySearch()].filter(Boolean))formSizes.observe(el);followDirectoryReader();return ready;};
    if(v.kind==="directory")return follow(browse(v,token));
    const updates=v.kind==="updates";
    let readUpdates;
    if(updates){
      readUpdates=nativeUpdates(token);
      main.append(div("between",hint("Shared changes from apps you follow."),button("Refresh",()=>paint(),"ap-link")));
    }else main.append(hint(line("Shared in this chat",origin.label)));
    return follow(list(v,token,{name:updates?"Filter shared updates":"Search shared items",local:updates,
      read:updates?readUpdates.read:cursor=>host.api({action:"shared",destination:origin.destination,query:v.query||"",cursor}),
      item:c=>{
        const kind=c.mode==="interactive"?"Interactive":c.mode==="form"?"Form":c.mode==="live"?"Live":"Snapshot";
        const entry=row(c.summary||c.name,line(c.name,kind,c.author,c.audience),()=>openCard(c),c.name);
        const source=appSource(c),reference=sharedEventReference(c);
        if(source||reference){
          const meta=node("span",source?"ap-kind":"ap-hint",source);
          if(reference){
            const marker=node("bdi","",reference);marker.dir="ltr";
            if(source)meta.append(" · ");meta.append(marker);
          }
          entry.querySelector(".ap-copy").prepend(meta);
        }
        return entry;
      },
      empty:updates?"No shared updates yet.":"No app results have been shared here."})).then(()=>readUpdates?.ready);
  }

  // Keep only typed identities on the stack. A search hit, a Back action
  // or a newly visible tab must never reopen the old description on trust.
  const changedMatch=()=>Object.assign(Error("This result changed or is no longer available."),{status:409});
  async function exactMatch(ref){
    const {id,kind}=ref;
    const page=await host.api({action:"discover",query:id,kinds:[kind],cursor:0});
    const hit=page.items.find(h=>h.id===id&&h.kind===kind);
    if(!hit||hit.app!==ref.app||hit.revision!==ref.revision||hit.operation!==ref.operation||
      hit.version!==ref.version)throw changedMatch();
    return hit;
  }
  // Discovery identifies public authors, not a contact grant. A person may
  // still have published evidence after leaving the Team. The same current
  // roster and exact identity check serve search, profiles and source authors.
  const contactMember=id=>host.owner&&host.openPerson&&host.members?.()?.get(id);
  // A read-only navigation from Find saves typed route
  // identities, never the loaded author, source content or a provider form.
  function findReturn(direct,position){
    if(!stack.every(v=>v.kind==="directory"||v.kind==="match"&&!v.openNative))return;
    remember();
    current().focus=direct.dataset.returnKey;
    Object.assign(current(),position);
    const pages=stack.map(({kind,title,author,query,filter,pages,scroll,focus,focusVisible,caret,ref,referenceIdentity})=>
      ({kind,title,author,query,filter,pages,scroll,focus,focusVisible,caret,ref,referenceIdentity}));
    const closed=serial+1;
    return launcher=>{
      // Closing the old panel advances its generation once. A newer
      // deliberate opening or account change must not resurrect this route.
      if(serial===closed&&!current())launch(pages.at(-1),launcher,pages.slice(0,-1));
    };
  }
  function contactAction(id,token,{ref={kind:"person",id},source,profile=false,cls="ap-link",title,labelNode}={}){
    const member=contactMember(id);
    if(!member||labelNode&&labelNode.textContent!==member.name)return [];
    const eligible=()=>contactMember(id)?.name===member.name;
    let pressedWhileDisabled=false;
    const info=status(),direct=button(title||(profile?"Open profile":"Message"),async e=>{
      if(e.detail&&pressedWhileDisabled)return;
      if(!live(token)||!direct.isConnected||direct.disabled||direct.hidden)return;
      if(!eligible()){check();return;}
      const current=()=>live(token)&&direct.isConnected&&!direct.hidden;
      // WebKit can leave focus on the dialog after a tap or click. Let the
      // pending status track that action until focus moves elsewhere.
      const focused=document.activeElement===direct||document.activeElement===host.root;
      const initial={scroll:body.scrollTop,focusVisible:!!elementPlacement(direct)?.full};
      const reveal=focused&&initial.focusVisible;
      const pane=direct.closest(".ap-scroll,.ap-bar");
      progressInStatus(info,"Opening…","Still opening…");
      if(focused){info.tabIndex=-1;info.focus({preventScroll:true});if(reveal)revealInPane(info,pane);}
      const scroll=pane?.scrollTop,statusScroll=body.scrollTop;
      let owned=focused&&document.activeElement===info;
      const abandon=()=>{owned=false;};
      if(owned)info.addEventListener("blur",abandon,{once:true});
      const follows=()=>current()&&(owned&&document.activeElement===info||
        !focused&&[direct,document.body].includes(document.activeElement));
      direct.disabled=true;
      try{
        if(source){
          const {item}=await host.knowledge(source.key);
          if(!current())return;
          if(item?.key!==source.key||item.kind!==source.kind||item.author!==id||
            item.revision!==source.revision||item.version!==source.version)throw changedMatch();
        }
        const hit=await exactMatch(ref);
        if(current()){
          const now=contactMember(id);
          if(!now||now.name!==member.name||hit.title!==member.name)throw changedMatch();
          const position=body.scrollTop===statusScroll?initial:
            {scroll:body.scrollTop,focusVisible:!!elementPlacement(direct)?.full};
          info.textContent=follows()?host.openPerson(id,profile,findReturn(direct,position))||"":"";
        }
      }catch(e){
        if(current()){
          const show=owned&&document.activeElement===info&&reveal&&pane?.scrollTop===scroll;
          info.textContent=message(e);
          if(show)revealInPane(info,pane);
        }
      }
      finally{
        info.removeEventListener("blur",abandon);
        direct.disabled=false;
        if(current()&&owned&&document.activeElement===info){
          // Keep a readable status focused when returning to the button would
          // put the keyboard focus outside the pane.
          if(!info.textContent||elementPlacement(direct)?.full)direct.focus({preventScroll:true});
        }
        else if(current()&&!focused)recoverFocus(direct);
      }
    },cls);
    function updateLabel(){
      const label=host.memberLabel?.(id,member.name)||member.name;
      if(labelNode)setMemberName(labelNode,label);
      if(!profile)direct.ariaLabel="Message "+label;
    }
    updateLabel();
    direct.dataset.returnKey=(profile?"profile:":"message:")+id;
    direct.dataset.contact=id;
    // A second press can blur the pending status. It can also click a
    // re-enabled button if the read fails before the pointer comes up.
    direct.onpointerdown=e=>{
      if(!e.isPrimary||e.button!==0)return;
      pressedWhileDisabled=direct.disabled;
      if(pressedWhileDisabled)e.preventDefault();
    };
    function check(){
      if(direct.hidden)return;
      if(eligible()){updateLabel();return;}
      const focused=document.activeElement===direct;
      const reveal=focused&&elementPlacement(direct)?.full&&contactScroll.focused()!==direct;
      const pane=direct.closest(".ap-scroll,.ap-bar");
      info.textContent="This contact changed. Refresh results.";
      if(focused){info.tabIndex=-1;info.focus({preventScroll:true});}
      direct.hidden=true;
      if(reveal&&document.activeElement===info)revealInPane(info,pane);
    }
    contactChecks.set(direct,check);
    return [direct,info];
  }
  function retainMatchFocus(follow,render){
    const prior=document.activeElement,inside=frame.contains(prior);
    // A newer toolbar choice has the same action on the freshly authorized
    // view. Do not move to its heading merely because the old node is gone.
    const control=prior===top.firstElementChild?"back":prior===top.lastElementChild?"close":
      prior?.matches(".ap-size")?"size":null;
    render(follow);
    if(!follow&&inside&&!prior.isConnected&&[document.body,host.root].includes(document.activeElement)){
      const target=control==="back"?top.firstElementChild:control==="close"?top.lastElementChild:
        top.querySelector(control==="size"?".ap-size":".ap-heading");
      target?.focus({preventScroll:true});
    }
  }
  function resolvedMatch(view,opening){
    retainMatchFocus(opening.owned(),focus=>{
      host.rememberApp?.(view.app);
      push(view,true,focus);
    });
  }
  async function openMatch(hit,token,opening){
    const {kind,id}=hit,changed=changedMatch;
    if(kind==="app"){
      const app=await lookup(hit.app);
      if(!live(token))return;
      if(app.revision!==hit.revision||app.enabled!==hit.enabled||!!app.native!==!!hit.native)throw changed();
      return openApp(app,opening);
    }
    // One current grant and schema check. Don't ask a remote app for
    // metadata until the user explicitly opens the operation.
    const {app,item}=await host.api({action:"resolve",app:hit.app,revision:hit.revision,
      tool:hit.operation,reference:id,...(hit.version?{version:hit.version}:{})});
    if(!live(token))return;
    if(app?.id!==hit.app||app.revision!==hit.revision||!!app.native!==!!hit.native||
      !app.enabled||!app.permissions?.invoke||item?.name!==hit.operation||!item.version||
      (hit.version!=null&&hit.version!==item.version))throw changed();
    const {name,version,title:toolTitle,effect,fresh}=item;
    const tool={name,version,title:toolTitle,effect,fresh};
    resolvedMatch({kind:"tool",title:app.name,app,tool,prepared:item},opening);
  }
  function showNativeOpenFailure(v,failure=v.nativeOpenFailure){
    // Keep only the public terminal message and the next explicit action,
    // not an earlier schema, permission or result.
    v.nativeOpenFailure=failure;
    const next=button(failure.retry?"Try again":"Back to results",()=>{
      if(current()!==v||v.nativeOpenFailure!==failure||!next.isConnected||!valid(origin))return;
      if(!failure.retry)return back();
      delete v.nativeOpenFailure;paint();
    },failure.retry?"ap-retry":"ap-primary");
    next.dataset.returnKey=failure.retry?"native-open-retry":"native-open-back";
    main.append(hint(failure.text),next);
  }
  async function matchPage(v,token){
    const {ref,openNative}=v,{kind,id}=ref,changed=changedMatch,exact=()=>exactMatch(ref);
    function action(title,go,returnKey){
      const info=status(),open=button(title,async()=>{
        if(!live(token)||open.disabled)return;
        const focused=document.activeElement===open;
        const position=returnKey&&{scroll:body.scrollTop,focusVisible:!!elementPlacement(open)?.full};
        open.disabled=true;
        progressInStatus(info,"Opening…",kind==="operation"?"Still opening. No operation has run.":"Still opening…");
        if(focused){info.tabIndex=-1;info.focus({preventScroll:true});}
        const opening=watchMatchFocus(info);
        try{
          const warning=await go(opening,open,position);
          if(live(token))info.textContent=warning||"";
        }catch(e){
          if(!live(token))return;
          if(definite(e)){
            const follow=opening.owned();
            replaceContent(hint(message(e)));bar.replaceChildren();
            if(follow&&[document.body,host.root].includes(document.activeElement))top.firstElementChild.focus({preventScroll:true});
            return;
          }
          info.textContent=message(e);
        }finally{
          const follow=opening.owned();
          opening.finish();
          open.disabled=false;
          if(live(token)&&follow){
            if(document.activeElement===info)open.focus({preventScroll:true});
            else recoverFocus(open);
          }
        }
      },"ap-primary");
      if(returnKey)open.dataset.returnKey=returnKey;
      bar.append(open,info);
    }
    if(host.owner&&host.knowledge&&["method","solution","note","guide","tool"].includes(kind)){
      const {item}=await host.knowledge(id);
      if(!live(token))return;
      if(item?.key!==id||referenceKind(item)!==kind)throw changed();
      main.append(node("span","ap-kind",sourceLabel({...item,kind},{exactKnowledge:true})),heading(referenceTitle(item)));
      // The exact published reference already distinguished this choice in
      // Find. Keep that visible context with its matching read-only detail.
      if(v.referenceIdentity){
        const mark=node("bdi","ap-kind ap-match-reference",v.referenceIdentity);mark.dir="ltr";main.append(mark);
      }
      main.append(node("p","ap-reading",item.body));
      if(item.release)main.append(hint(line(item.release,reviewProgress(item)||releaseUsage(item))));
      if(item.example)main.append(node("p","ap-reading",item.example));
      if(item.source)main.append(hint(kind==="solution"?"Topic · "+item.source:item.source));
      const author=["method","tool","note"].includes(kind)&&contactMember(item.author);
      if(author)main.append(...contactAction(author.id,token,{source:item,title:"Message "+memberDisplayName(author.name)}));
      body.role="region";body.ariaLabel=line(referenceTitle(item),v.referenceIdentity);
      if(host.openReference){
        action("Open in Knowledge",(opening,open,position)=>host.openReference(id,findReturn(open,position),open),"open-reference");
        placeFormActions();
        for(const el of [frame,top,tabs,main,bar])formSizes.observe(el);
      }
      fitReferenceReader();referenceSize.observe(body);referenceSize.observe(main);
      return;
    }
    if(openNative){
      if(v.nativeOpenFailure)return showNativeOpenFailure(v);
      const opening=watchMatchFocus(top.querySelector(".ap-heading"),v.matchFollow);
      delete v.matchFollow;
      try{
        const hit=await exact();
        if(!live(token))return;
        if(hit.native!==true||kind==="operation"&&hit.enabled!==true)throw changed();
        return await openMatch(hit,token,opening);
      }catch(e){
        if(!live(token))return;
        return showNativeOpenFailure(v,{text:message(e),retry:!definite(e)});
      }finally{opening.finish();}
    }
    const hit=await exact();
    if(!live(token))return;
    const label=heading(referenceTitle(hit));
    main.append(node("span","ap-kind",sourceLabel(hit)),label);
    if(hit.description&&(kind!=="operation"||hit.description!==hit.name))
      main.append(node("p","ap-reading",hit.description));
    if(kind==="person"&&host.owner&&host.openPerson){
      if(Array.isArray(hit.evidence)&&hit.evidence.length){
        const rows=hit.evidence.map(item=>({...item,id:item.reference,
          note:line(evidenceLabels[item.status],operatorGroupEvidence(item.checks,item.uses))}));
        const marks=identitySuffixes(rows,item=>item.title,item=>"Reference "+item.reference,{
          labels:(item,mark)=>[[mark,item.title].filter(Boolean).join(" "),[mark,item.title,item.note].filter(Boolean).join(" ")]
        });
        main.append(heading("Verified shared work"),...rows.map(item=>{
          const referenceIdentity=marks.get(item.id);
          const entry=row(item.title,item.note,
            ()=>push({kind:"match",title:"Evidence",referenceIdentity,
              ref:{kind:item.reference.split(":")[0],id:item.reference,version:item.version}}));
          entry.dataset.returnKey=JSON.stringify(["evidence",item.reference,item.version]);
          if(referenceIdentity){
            const marker=node("bdi","ap-kind",referenceIdentity);marker.dir="ltr";
            entry.querySelector(".ap-copy").prepend(marker);
          }
          return entry;
        }));
      }
      const references=button("Published references",()=>push(findView(id)),"ap-link");
      references.dataset.returnKey="published-references";
      main.append(references);
      const contact=contactAction(id,token,{ref,profile:true,cls:"ap-primary",labelNode:label});
      if(contact.length)bar.append(...contact);
      else main.append(hint("This published contributor is not currently in the Team."));
    }
    if(kind!=="app"&&kind!=="operation")return;
    const operation=kind==="operation";
    if(operation&&hit.operation!==hit.title)main.append(hint(hit.operation));
    const title=operation?"Open operation":"Open app";
    if(!hit.native&&hit.enabled)main.append(hint("To open, Studio requests details from "+hit.provider+". Your chat stays here."));
    action(title,opening=>openMatch(hit,token,opening));
  }
  async function findApp(id){
    const data=await catalog({query:id});
    return data.items.find(item=>item.id===id);
  }
  async function lookup(id){
    const found=await findApp(id);
    if(!found)throw Object.assign(Error("This app is no longer available."),{status:403});
    return found;
  }

  // Pull private change notices only in Updates, once per visit and only
  // for a subscriber. Browsing the list does not acknowledge anything.
  function nativeUpdates(token){
    const feed=div("notices");
    feed.hidden=true;main.append(feed);
    // Show shared cards as soon as they arrive. Back restores the focused
    // notice only once the fresh, separately authorized list has settled.
    let generation=0;
    const notices={read:async cursor=>{
      const seq=cursor?generation:++generation;
      if(!cursor){feed.hidden=true;feed.replaceChildren();delete notices.ready;}
      const page=await host.api({action:"updates",after:cursor});
      if(!cursor&&live(token)&&seq===generation&&page.following)notices.ready=loadPrivate(seq);
      return page;
    }};
    return notices;
    async function loadPrivate(seq){
      const notice=showProgress(hint(""),"Checking for changes…","Still checking for private updates…");
      feed.hidden=false;
      feed.replaceChildren(div("private",icon("lock"),"Private updates"),notice);
      try{
        const {items}=await host.api({action:"changes"});
        if(!live(token)||seq!==generation)return;
        notice.textContent=items.length?"Open an app to mark its update as seen.":"You’re up to date.";
        for(const {app,name,revision,stamp} of items){
          const entry=row(name,"Open app",()=>push({kind:"app",title:name,app,update:{revision,stamp}}));
          entry.dataset.returnKey="update:"+app;feed.append(entry);
        }
      }catch(e){if(live(token)&&seq===generation)notice.textContent=message(e);}
    }
  }

  function forget(app,exactRevision=false){
    const matches=(id,revision)=>id===app.id&&(!exactRevision||revision===app.revision);
    for(const [key,value] of drafts)if(matches(value.app,value.revision))drafts.delete(key);
    for(const job of calls.values())if(job.again&&matches(job.again.body.app,job.again.body.revision))delete job.again;
    // A selection and its confirmation belong to the grant that supplied
    // them. Back may reopen a receipt, never either form under a new grant.
    for(const view of stack){
      if(!matches(view.app?.id,view.app?.revision))continue;
      if(view.kind==="result"){
        delete view.result;delete view.checked;delete view.viewStamp;delete view.applied;
      }
      if(view.choice||view.review){
        delete view.choice;delete view.review;delete view.retry;
        view.expired=true;
      }
    }
  }
  async function preference(app,values,control){
    const token=serial,entry=session;
    if(!live(token)||control.disabled)return;
    const view=current(),{observed,fromCard}=view;
    // An opening shared post names its app before it has a Pin control.
    const invalidateLookup=()=>{
      if(currentApp()?.id===app.id||current()?.card?.app===app.id)settingsChange++;
    };
    const grant=preferenceKey(app);
    // An explicit Enable from a current Off view begins a new local input
    // lifetime. Neither the old draft nor an older Disable receipt owns it.
    // This is only local retirement; the normal server checks still decide
    // whether an enabled view or a retry is available.
    if(values.enabled===true&&!app.enabled){
      forget(app);
      preferenceGrants.set(grant,{order:++preferenceOrder,accepted:false});
    }
    const inputLifetime=preferenceGrants.get(grant);
    main.querySelector(".ap-preference-refusal")?.remove();
    const matches=()=>Object.keys(values).every(key=>app[key]===values[key]);
    const info=status(),saving="Saving…",slow="Still saving. Please wait…";
    info.classList.add("ap-setting-status");
    const checking="Checking the current setting…",changed="This setting changed again.";
    const value="subscribed" in values?settingSlot(info,[
      saving,slow,checking,changed,followStatus(app,false),followStatus(app,true)
    ],slow):info;
    progressInStatus(value,saving,slow);
    if(control.nextElementSibling?.getAttribute("role")==="status")control.nextElementSibling.remove();
    control.after(info);
    // Disabling the focused button first drops the keyboard position.
    // Keep Tab anchored here until the user chooses another destination.
    // WebKit can leave focus on the surrounding dialog after a tap.
    if(document.hasFocus()&&(document.activeElement===control||document.activeElement===host.root)){
      info.tabIndex=-1;info.focus({preventScroll:true});
    }
    control.disabled=true;
    let removeInfo=false;
    const onStatus=()=>document.hasFocus()&&document.activeElement===info;
    const inView=()=>elementPlacement(info)?.full;
    const feedback=text=>updateSettingNotice(info,text);
    // A matching read after a lost response confirms exactly the same
    // choice. Keep the same feedback and keyboard position in both cases.
    function confirmed(){
      if("subscribed" in values)feedback(followStatus(app));
      else removeInfo=true;
    }
    // Activation moves focus to the status before the browser necessarily
    // reveals the button. Show it now. Later updates respect scrolling away.
    if(onStatus())info.scrollIntoView({block:"nearest",behavior:"instant"});
    try{
      const guard=fromCard&&values.enabled?{from_event:fromCard.event}:{};
      const preference=app.preference_stamp?{preference_stamp:app.preference_stamp}:{};
      const {item}=await host.api({action:"preferences",...identity(app),...values,...guard,...preference});
      if(entry!==session)return;
      if(values.enabled===true&&item.id===app.id&&item.revision===app.revision&&item.enabled===true&&
         inputLifetime&&preferenceGrants.get(grant)===inputLifetime)inputLifetime.accepted=true;
      invalidateLookup();
      if("enabled" in values)host.changed?.(null);
      const reconcile=!live(token)||observed!==current().observed;
      if(reconcile&&currentApp()?.id===app.id)await currentAccess(token,true);
      else{
        const newer=preferenceGrants.get(grant);
        // An obsolete acknowledgment cannot retire an input for a
        // different installation revision of the same app ID.
        if(!item.enabled&&!(newer!==inputLifetime&&newer?.accepted))forget(app,!live(token));
        catalog().catch(()=>{});
      }
      if(!live(token))return;
      if(reconcile&&!matches()){
        feedback(changed);
        return;
      }
      if("pinned" in values||"subscribed" in values){
        if("pinned" in values)app.pinned=item.pinned;
        else app.subscribed=item.subscribed;
        syncPreferences(app);
        confirmed();
      }else{
        if(!reconcile)Object.assign(app,item);
        repaintAccess();
      }
    }catch(e){
      if(entry!==session)return;
      if(!definite(e)||e?.status===409)invalidateLookup();
      // Another session may already have enabled this app, or this post
      // may have lost its grant. Read both again without repeating the save.
      if(fromCard&&values.enabled&&e?.status===409&&live(token)){
        return push({kind:"app",app:app.id,title:app.name,fromCard,conflict:message(e)},true);
      }
      if(!app.native&&e?.status===409){
        // The previously reviewed grant no longer matches. Read the current
        // settings before a new deliberate choice, never resend this one.
        if(live(token)){
          updateSettingNotice(info,message(e),{error:true});
          if(view.kind==="app")view.preferenceRefusal={token,info};
        }
        try{
          if(currentApp()?.id===app.id)await currentAccess(token,true);
          else catalog().catch(()=>{});
        }finally{
          if(view.preferenceRefusal?.info===info)delete view.preferenceRefusal;
        }
        return;
      }
      // A missing response can mean the preference is already saved. Read
      // the current state, including disabled apps, without a second write.
      if(!definite(e)){
        if(live(token)){
          if(control.dataset.returnKey)info.dataset.returnKey=control.dataset.returnKey;
          feedback(checking);
        }
        // Rechecking a shared post rebuilds its access panel. Carry the
        // notice only to that review, and show it only if still disabled.
        if(fromCard&&values.enabled&&current()?.fromCard===fromCard)current().checkEnable=true;
        if(currentApp()?.id===app.id)await currentAccess(token,true);
        else catalog().catch(()=>{});
        if("enabled" in values)host.changed?.(null);
        if(live(token)&&matches())return confirmed();
      }
      if(!live(token))return;
      updateSettingNotice(info,message(e),{error:true});
    }finally{
      control.disabled=false;
      // Only the settled explanation belongs in the tab order, including
      // one carried into the refreshed view. Leave newer focus alone.
      if(main.contains(info)&&info.classList.contains("ap-setting-detail"))info.tabIndex=0;
      // A short pane may only fit the reply. Keep it as the keyboard
      // anchor until Shift+Tab so focus never jumps to a hidden retry.
      if(live(token)&&onStatus()&&(removeInfo||!main.contains(info)||inView()&&elementPlacement(control)?.full)){
        control.focus({preventScroll:true});
      }
      if(removeInfo)info.remove();
    }
  }
  function settings(app){
    const box=node("details","ap-settings"),access=app.permissions;
    // The shell can host several workspaces. Observe only this open view.
    for(const el of [frame,top,tabs,main,bar])formSizes.observe(el);
    // A queued toggle event may arrive after Tab has already reached Run.
    formOpen.observe(box,{attributes:true,attributeFilter:["open"]});
    box.append(node("summary","","Access & updates"),hint(app.native?
      access.invoke?"Private views are for you. Review each change before confirming.":"You can’t use this app right now.":line(
        access.invoke?"Run privately":"No run permission",
        access.present?"Share permitted results":"No sharing permission"
      )));
    if(access.subscribe){
      box.append(hint(app.native?"See new changes privately in Find & apps → Updates. Following starts now and sends no alerts.":
        "Follow changes to shared items you can see. Find them under Find & apps → Updates."));
      const follow=button("",()=>preference(app,{subscribed:!app.subscribed},follow),"ap-follow");
      showFollow(follow,app);
      box.append(follow);
    }else if(!app.native)box.append(hint("Following shared updates isn’t available for this app."));
    const wider=app.native&&app.off_label&&app.off_notice;
    box.append(hint(wider?"Turning this off also removes your pin and stops your updates.":
      "Disabling turns this app off for you, removes your pin and stops updates."));
    if(app.native)box.append(hint(app.off_notice||"Existing permissions and work continue. Use their original controls to revoke access or stop work."));
    const disable=button(wider?app.off_label:app.native?"Turn off for me":"Disable app",()=>{
      if(!wider)return preference(app,{enabled:false},disable);
      const cancel=button("Keep on",()=>{
        if(!confirm.disabled){review.replaceWith(disable);disable.focus();}
      });
      const confirm=button("Confirm turn off",async()=>{
        cancel.disabled=true;
        try{await preference(app,{enabled:false},confirm);}
        finally{cancel.disabled=false;}
      },"ap-link");
      // Keep the original tap area harmless, including a wrapped label.
      // Confirm always starts below it, even on a narrow phone.
      cancel.style.minHeight=disable.getBoundingClientRect().height+"px";
      const review=div("actions",cancel,confirm);
      review.classList.add("ap-turnoff");
      disable.replaceWith(review);
      cancel.focus({preventScroll:true});
    },"ap-link");
    disable.dataset.returnKey="disable";
    box.append(disable);
    return box;
  }
  async function appPage(v,token,refusal,loading){
    if(v.fromCard&&!v.app.enabled){
      // An installation can still allow a different operation. Check the
      // shared event itself before offering to enable it for this one.
      // A missing grant belongs on the refusal screen. Only a failed read needs a retry.
      const [app,card]=await Promise.all([typeof v.app==="string"?findApp(v.app):v.app,
        currentCard(v.fromCard)]);
      if(!live(token))return;
      const allowed=app&&(app.enabled?card?.can_fill||card?.data!=null||card?.choices:card?.can_enable);
      if(!allowed||v.fromCard.revision!==app.revision||!app.permissions.invoke||(v.conflict&&!app.enabled)){
        main.append(status(v.conflict||"Access to this shared result has changed."),
          button("Back to post",back,"ap-primary"));
        return;
      }
      delete v.conflict;
      v.app=app;
    }else if(typeof v.app==="string"){
      const app=await lookup(v.app);
      if(!live(token))return;
      // The panel is already open. A late lookup must respect focus
      // that has moved back to the conversation.
      v.app=app;v.title=app.name;paint(true);
      return;
    }
    const a=v.app;
    if(v.update){
      const {revision,stamp}=v.update;
      delete v.update;
      if(!a.native||a.revision!==revision||!a.enabled||!a.subscribed||!a.permissions.subscribe||!a.permissions.invoke){
        main.append(hint("This update is no longer available. Return to Updates to check again."));
        return;
      }
      host.api({action:"acknowledge",...identity(a),stamp}).catch(()=>{
        if(live(token))main.prepend(status("This update may still be listed. Check Updates again for newer changes."));
      });
    }
    main.append(div("identity",logo(a.name),div("copy",node("strong","",a.provider),
      hint(line(a.native?"Built-in app":a.builtin?"Built into Studio":a.id,a.enabled?"Enabled for you":"Off for you")))));
    const checkEnable=v.checkEnable;
    delete v.checkEnable;
    if(refusal){
      refusal.classList.add("ap-preference-refusal");
      if(a.enabled)main.append(refusal);
    }
    if(a.enabled&&v.fromCard){
      // Reviewing a shared post doesn't need a provider connection.
      main.append(button(v.fromCard.mode==="form"?"Back to form":v.fromCard.mode==="live"?"Back to poll":"Back to snapshot",back,"ap-primary"));
      return;
    }
    if(a.description)main.append(node("p","ap-hint ap-description",a.description));
    if(!a.enabled){
      const enable=button("Enable app",()=>preference(a,{enabled:true},enable),"ap-primary");
      enable.dataset.returnKey="enable";
      const native=a.off_label?"Enabling this app won’t restore expired approvals. Request fresh approval before using it again.":
        a.off_notice||"Your existing permissions still apply. Review changes before confirming.";
      const allowed=a.native?native:a.permissions.invoke?(a.permissions.present?
        "You choose when to run privately and share permitted results.":"You can run privately. Sharing is unavailable."):
        "You don’t have permission to run operations.";
      const box=div("box",heading("Enable for yourself"),hint(allowed+" Enabling won’t send anything from your chat or follow updates."),enable);
      // The next save replaces the status beside the button, even on refusal.
      if(refusal)box.append(refusal);
      else if(checkEnable)box.append(status("This app is still off. Try again."));
      main.append(box);
      return;
    }
    const historyTitle=a.native?"My receipts":"My results";
    const historyButton=button(historyTitle,()=>push({kind:"results",title:historyTitle,app:a}),"ap-link");
    historyButton.dataset.returnKey="results";
    // Settings are usable while operations load. Keep progress below them
    // so its removal cannot move a button during a press.
    main.append(div("between",a.permissions.invoke?historyButton:hint("Personal settings"),settings(a)),loading);
    if(!a.permissions.invoke){
      main.append(hint("You can’t run operations on this installation."));
      return;
    }
    let first=await host.api({action:"tools",...identity(a)});
    if(!live(token))return;
    if(first.items.length===1&&first.next==null){
      return toolPage({app:a,tool:first.items[0]},token);
    }
    const operationLabels=new WeakMap();
    function distinguishOperations(out){
      // Provider titles are not operation identities. Resolve collisions
      // across every loaded page without replacing the original buttons.
      const rows=[...out.children].map(row=>({row,...operationLabels.get(row)}));
      const marks=identitySuffixes(rows,row=>row.parts.join(" "),row=>row.id,{
        // The description is clipped to a preview; it cannot establish
        // the identity of operations with the same title and effect.
        labels:(row,mark)=>[[...row.parts.slice(0,-1),mark].filter(Boolean).join(" "),
          [...row.parts,mark].filter(Boolean).join(" ")]
      });
      for(const {row,id} of rows){
        const copy=row.querySelector(".ap-copy"),old=copy.querySelector(".ap-operation-key"),mark=marks.get(id);
        if(mark){
          if(old){if(old.textContent!==mark)old.textContent=mark;}
          else copy.append(node("bdi","ap-kind ap-operation-key",mark));
        }else old?.remove();
      }
    }
    return list(v,token,{name:"Find an operation",empty:"No available operations.",distinguish:distinguishOperations,
      read:cursor=>{
        if(first&&!cursor&&!v.query){const result=first;first=null;return result;}
        first=null;
        return host.api({action:"tools",...identity(a),query:v.query||"",cursor});
      },
      item:tool=>{
        const entry=row(tool.title||label(tool.name),tool.description,()=>push({kind:"tool",title:a.name,app:a,tool,
          operationIdentity:entry.querySelector(".ap-operation-key")?.textContent||""}));
        entry.classList.add("ap-operation-row");
        if(a.native)entry.querySelector(".ap-copy").prepend(node("span","ap-effect",line(
          tool.effect==="change"?"Change":tool.effect==="read"?"Private view":"Check access",
          tool.fresh?"Recent sign-in":"")));
        operationLabels.set(entry,{id:tool.name,parts:[...entry.querySelector(".ap-copy").children].map(el=>el.textContent)});
        return entry;
      }});
  }
  function history(v,token){
    const a=v.app;
    main.append(hint(a.native?"These receipts show request status. Open the app for current details.":line(a.name,appSource(a),"Only you in Studio")));
    const receipts=new WeakMap();
    function distinguishReceipts(out){
      const rows=[...out.children].map(el=>({el,...receipts.get(el)}));
      const refs=new Map();
      for(const row of rows){
        const short=receiptRef({request_id:row.id});
        if(!refs.has(short))refs.set(short,new Set());
        refs.get(short).add(row.id);
      }
      // The two-line summary is only a preview. The complete tool and
      // time line must distinguish rows even when their endings are hidden.
      const marks=identitySuffixes(rows,row=>row.title,row=>{
        const short=receiptRef({request_id:row.id});
        return "Receipt "+(refs.get(short).size>1?"#"+row.id:short);
      },{labels:(row,mark)=>[line(row.subtitle,mark),line(row.title,row.subtitle,mark)]});
      for(const row of rows){
        const copy=row.el.querySelector(".ap-copy"),old=copy.querySelector(".ap-receipt-key"),mark=marks.get(row.id);
        if(mark){
          if(old){if(old.textContent!==mark)old.textContent=mark;}
          else copy.append(receiptMarker(mark));
        }else old?.remove();
      }
    }
    return list(v,token,{name:a.native?"Search my receipts":"Search my results",empty:a.native?"No receipts yet.":"No private results yet.",
      read:cursor=>host.api({action:"results",...identity(a),cursor,query:v.query||""}),
      distinguish:distinguishReceipts,
      item:r=>{
        const title=a.native&&r.state==="cancelled"?"Cancelled before processing":
          r.state==="succeeded"?r.summary:stateName[r.state]||"Unavailable";
        const subtitle=line(r.tool&&label(r.tool),when(r.updated),a.native&&receiptRef(r));
        const entry=row(title,subtitle,()=>push({kind:"result",title:a.name,app:a,source:r.request_id,
          savedResult:!a.native,receiptIdentity:entry.querySelector(".ap-receipt-key")?.textContent}));
        entry.querySelector(".ap-copy small").classList.add("ap-receipt-source");
        receipts.set(entry,{id:r.request_id,title,subtitle});
        return entry;
      }});
  }
  // A request can outlive its original form. Only the latest matching
  // view may observe settlement, without replaying the action.
  function settle(record,error){
    record.pending=false;
    if(error){
      // Keep only Studio's public refusal text, never the response body.
      record.refusal=message(error)||declined;
      delete record.again;
    }
    const resume=record.resume;
    delete record.resume;
    resume?.(error);
  }
  const callKey=(app,tool,dest=origin?.destination)=>JSON.stringify([...scoped(app,tool),dest?.thread,dest?.root]);
  // The private input belongs to this invitation. Pending calls still
  // share the ordinary operation lock across all entry points.
  function draftFor(app,key,choice,invite){
    const name=invite?JSON.stringify([key,invite.event,invite.stamp]):
      choice?JSON.stringify([key,choice.target,choice.arguments]):key;
    if(!drafts.has(name))drafts.set(name,{app:app.id,revision:app.revision,fields:new Map(),id:Symbol()});
    return drafts.get(name);
  }
  function draftForm(app,tool,draft,submit,choice){
    const controls=operationForm(app,tool,draft.fields,submit,choice,null,host.owner?host.members:null);
    controls.form.oninput=()=>{draft.edited=true;};
    return controls;
  }
  // Tool inputs survive navigation within this workspace. A response lives
  // only in its own reader, even if another copy shows the same question.
  function hasDraft(scope){
    // A request can still need its receipt even when it used only defaults.
    if(!scope&&(calls.size||[...drafts.values()].some(({fields,edited})=>edited&&fields.size)))return true;
    if((!scope||scope.contains(host.root))&&stack.some(v=>responseDirty(v.responseDraft)))return true;
    for(const [slot,render] of cards)
      if(render?.hasDraft?.()&&(!scope||scope.contains(slot)))return true;
    return false;
  }
  // A fresh row can replace an editor even when only a byline or reply
  // count changed. Hand off the existing inputs once, within this reader.
  // Recheck permission on the newly mounted row before showing any answer.
  function rememberResponses(scope){
    const held=new Map(),entry=session;
    for(const [slot,render] of cards){
      const answer=scope.contains(slot)&&render?.answer?.();
      if(answer)held.set(slot.dataset.appEvent,answer);
    }
    if(!held.size)return;
    const restore=()=>{
      if(entry===session)for(const [slot,render] of cards){
        const answer=held.get(slot.dataset.appEvent);
        if(answer&&slot.isConnected&&scope.contains(slot))render?.restoreAnswer?.(answer);
      }
      held.clear();
    };
    restore.hasDraft=()=>entry===session&&[...held.values()].some(responseDirty);
    return restore;
  }
  function needsResponseCheck(scope){
    for(const [slot,render] of cards)
      if(render?.deferred?.()&&scope.contains(slot))return true;
    return false;
  }
  // Only explicit navigation can ask. Session and access changes still
  // retire the editor immediately.
  function canReplace(scope,other=false){
    return !other&&!hasDraft(scope)||confirm("Discard unsent private responses?");
  }
  function canDiscard(scope){
    if(!canReplace(host.root,scope&&hasDraft(scope)))return false;
    // A participant's Back stack can reattach this very pane. Honor the
    // discard while its editors are still mounted, including on an unchanged read.
    if(scope)for(const [slot,render] of cards)
      if(scope.contains(slot)&&render?.hasDraft?.())render.discardDraft();
    return true;
  }
  const sameReceipt=(r,app,source)=>r.native===true&&r.present===false&&
    r.app===app.id&&r.revision===app.revision&&r.request_id===source;
  async function toolPage(view,token,inlineArgs,loading){
    const {app,tool,retry,invite}=view,choice=retry?.again?.choice||view.choice;
    // Consume a single explicit navigation click. Repainting or going Back
    // must never start even a read again.
    const picked=view.picked;
    delete view.picked;
    let review=view.review;
    if(app.native&&(!app.enabled||!app.permissions.invoke)){
      main.append(hint(unavailable));return;
    }
    const prepared=view.prepared;
    delete view.prepared;
    const item=prepared??(await host.api({action:"describe",...identity(app),tool:tool.name,version:tool.version,
      ...formRef(invite)})).item;
    // A settings update can arrive during describe. Wait before restoring
    // the selection or acting on a read shortcut, just as for a private result.
    if(checking)await currentAccess(token);
    if(!live(token))return;
    if(tool.name!==item.name||tool.version!==item.version)throw Error();
    const change=app.native&&item.effect==="change";
    if((review&&!change&&!retry)||(app.native&&(!["read","change"].includes(item.effect)||
       tool.effect!==item.effect||!!tool.fresh!==!!item.fresh))){
      main.append(hint("This operation changed. Open it again to check its current details."));return;
    }
    const key=callKey(app,tool);
    if(retry&&(calls.get(key)!==retry||retry.pending||!retry.again||retry.again.body.arguments!==review)){
      main.append(hint("Open the original operation to check its receipt."));return;
    }
    const fields=item.inputSchema?.properties||{};
    if(choice){
      const args=choice.arguments;
      if(!app.native||!args||Object.hasOwn(args,"confirm")||Object.keys(args).some(k=>!Object.hasOwn(fields,k)))
        throw Error("Check this selection again.");
      if(change&&!review&&Object.keys(fields).every(k=>Object.hasOwn(args,k)))review=args;
    }
    // A draft belongs to the particular target. Outstanding requests stay
    // visible even if the original form was reached by a different route.
    const draft=draftFor(app,key,choice,invite),formId=draft.id;
    const note=status(),{form,run,actions}=review?changeReview(app,item,review,submit,back,retry,choice):
      draftForm(app,item,draft,submit,choice);
    // Keep the selected row's visible marker, including any option number.
    // Dispatch and sharing still use the exact described operation.
    if(view.operationIdentity){
      const mark=node("bdi","ap-kind ap-operation-key",view.operationIdentity);
      mark.dir="ltr";form.querySelector(".ap-title")?.after(mark);
    }
    const action=run?.textContent;
    if(!review)current().hasInputs=!!form.querySelector("input,select,textarea");
    async function submit(args,run){
      // A fresh operation requires an empty slot. A retry must still own it.
      if(!live(token)||calls.get(key)!==retry||retry&&(!retry.again||retry.pending))return;
      if(invite){
        if(run.disabled)return;
        for(const entry of form.elements)entry.disabled=true;
        progressInStatus(note,"Checking form…","Still checking this form…");
        try{await checkForm(invite);}
        catch(e){
          if(live(token))rejected(e);
          return;
        }
        if(!live(token)||calls.has(key))return;
      }
      if(change&&!review){
        push({kind:"tool",title:"Review change",app,tool,review:args,choice,operationIdentity:view.operationIdentity});return;
      }
      const body=retry?.again.body||{action:"call",...identity(app),tool:item.name,version:item.version,
        ...formRef(invite),arguments:args,request_id:id()};
      const {request_id}=body,record={request_id,pending:true,formId},check=accessRead;
      if(change)view.submission=record;
      if(app.native)record.again={body,tool,choice,operationIdentity:view.operationIdentity};
      calls.set(key,record);
      if(!retry)draft.edited=false;
      for(const entry of form.elements)entry.disabled=true;
      run.textContent=change?"Submitting…":app.native?"Loading…":"Running privately…";
      progressInStatus(note,app.native?"You can check My receipts for status.":"You can come back to My results.",
        app.native?"Still waiting. You can check My receipts.":"Still waiting. You can check My results.");
      try{
        if(retry){
          // A delayed original may have committed while the user reviewed it.
          const {item:r}=await host.api({action:"receipt",...identity(app),request_id});
          if(calls.get(key)!==record)return;
          if(!live(token)||check!==accessRead||!record.again||r.state!=="not_recorded"||!sameReceipt(r,app,request_id)){
            settle(record);
            if(live(token))push({kind:"result",title:app.name,app,source:request_id,checked:check===accessRead?r:null},true);
            return;
          }
        }
        const data=await host.api(body);
        if(calls.get(key)!==record)return;
        if(app.native?data.item.state==="succeeded":data.item.state!=="unconfirmed"){
          calls.delete(key);delete record.again;
        }
        settle(record);
        const applied=app.native&&host.owner&&data.app_revision;
        const stamp=app.native&&host.owner&&data.view_stamp;
        // If a setting changed in flight, finish the existing access check
        // before exposing the one-time answer. Never run the operation twice.
        if(stamp&&check!==accessRead)await currentAccess(token);
        if(!live(token))return;
        const currentRead=check===accessRead||(stamp?current().observed===accessRead&&app.view_stamp===stamp:
          applied&&host.revision?.()===applied);
        showReceipt(app,request_id,currentRead?data.item:null,!!review,currentRead&&applied,currentRead&&stamp);
      }catch(e){
        if(calls.get(key)!==record)return;
        const denied=!retry&&definite(e)&&(app.native||e.status!==409);
        if(denied){calls.delete(key);draft.edited=true;}
        settle(record,denied?e:null);
        if(!live(token))return;
        if(denied)rejected(e);
        else showReceipt(app,request_id,!retry&&e?.status===409?null:{state:"unconfirmed",fresh:e?.status===428},!!review);
      }
    }
    function closeInvitation(){
      run.disabled=true;
      form.querySelector(".ap-view-link")?.remove();
    }
    function rejected(e){
      for(const entry of form.elements)entry.disabled=false;
      run.textContent=action;
      note.textContent=app.native&&e.status===428?"Confirm your sign-in in Settings. Your inputs are still here.":message(e);
      // A 409 from the shared read means the conversation closed. A 409
      // after dispatch follows the receipt path above instead.
      if(invite&&[409,410].includes(e.status))closeInvitation();
      else if(review&&[403,409,428].includes(e.status))run.disabled=true;
      recoverFocus(run.disabled?actions.firstElementChild:run);
    }
    // The form now owns progress during an inline run. A single-operation
    // app also has a results link and settings above the same form.
    loading?.remove();
    if(invite)main.append(hint(line(item.name,appSource(app))));
    main.append(form);
    if(!app.native)offerProvider(form,app,item,{tool:item.name,version:item.version},item,view.invite);
    if(!app.native&&app.enabled&&app.permissions.invoke&&app.permissions.present&&item.present&&
       origin.destination&&!origin.readOnly){
      main.append(button("Share blank form…",()=>push({kind:"preview",title:"Share blank form",app,
        source:item.form_source||"form:"+item.version+":"+item.name,blank:true,
        operationIdentity:view.operationIdentity}),"ap-link ap-blank"));
    }
    if(!run)return;
    bar.append(actions,note);
    // Place a late action before first paint. The size observer handles
    // later changes, but otherwise the footer can cover the focused field
    // for a frame while the operation description arrives.
    placeFormActions();
    // An already docked bar also takes space when it gains its actions.
    controlReader?.resize();
    const returned=current().returned;
    delete current().returned;
    const previous=calls.get(key)??(returned?.key===key&&returned);
    if(previous&&!retry){
      update();
      if(previous.pending)previous.resume=update;
    }else if(invite&&inlineArgs){
      await submit(inlineArgs,run);
    }else if(picked&&choice&&!change&&!review&&!item.fresh&&
             requiredInputs(item.inputSchema)?.every(k=>Object.hasOwn(choice.arguments,k))){
      await submit(choice.arguments,run);
    }
    function update(error){
      if(!live(token))return;
      // The lock covers this operation. An error belongs only to the
      // selection that was submitted, even if another form is open now.
      const earlier=previous.formId!==formId;
      if(error&&!earlier)return rejected(error);
      const held=calls.get(key)===previous;
      for(const entry of form.elements)entry.disabled=held;
      if(error||previous.refusal){
        if(invite&&previous.closed?.event===invite.event&&previous.closed.stamp===invite.stamp){
          closeInvitation();
          note.textContent="An earlier request was declined. This form changed. Reopen it from the chat.";
        }else note.textContent="An earlier request was declined. This selection hasn’t been submitted.";
        return;
      }
      if(earlier)note.textContent=!held?"Request finished for the earlier form. ":previous.pending?
        "An earlier request is in progress. ":"An earlier request is unconfirmed. ";
      else note.textContent=!held?"Request finished. ":previous.pending?"A request is in progress. ":"Your last request is unconfirmed. ";
      // Back can return here while the interactive view's request is
      // still in flight. Let its response settle before reading a receipt.
      const check=button("Check receipt",()=>showReceipt(app,previous.request_id,null,!!review),"ap-link");
      check.disabled=previous.pending;
      note.append(check);
      if(held&&!previous.pending&&!app.native)note.append(button("Start a new request",()=>{
        if(!live(token)||calls.get(key)!==previous)return;
        calls.delete(key);draft.fields.clear();paint();
      },"ap-link"));
      if(!previous.pending)recoverFocus(note.querySelector("button"));
    }
  }
  function showReceipt(app,source,result,replace=false,applied,viewStamp){
    push({kind:"result",title:app.name,app,source,result,applied,viewStamp},replace);
  }
  async function receipt(v,token){
    const {app,source,submission}=v;
    if(submission&&(!app.enabled||!app.permissions.invoke)){
      main.append(status(unavailable));return;
    }
    if(submission?.refusal){
      main.append(status(submission.refusal));return;
    }
    if(submission?.pending){
      main.append(progressInStatus(status(),"Submitting…","Still waiting. You can check My receipts."));
      submission.resume=error=>{
        if(!live(token))return;
        if(error)replaceContent(status(app.enabled&&app.permissions.invoke?message(error):declined));
        else paint(true);
      };
      return;
    }
    delete v.submission;
    const direct=!!v.result;
    if(!direct&&!v.checked)v.receiptRead=token;
    const r=v.result||v.checked||(await host.api({action:"receipt",...identity(app),request_id:source})).item;
    delete v.result;delete v.checked;
    if(!live(token))return;
    if(r.state!=="withheld")delete v.receiptRead;
    if(app.native&&!direct&&!sameReceipt(r,app,source)){
      main.append(hint("Couldn’t verify this receipt."),button("Check receipt",()=>paint(),"ap-retry"));return;
    }
    if(app.native&&r.state==="not_recorded"){
      const pending=heading("No receipt yet");pending.classList.add("ap-pending-receipt");
      main.append(pending,hint("The original request may still arrive."));
      const check=button("Check receipt",()=>paint(),"ap-retry");
      bar.append(check);
      const [key,job]=Array.from(calls).find(([,record])=>record.request_id===source)||[];
      if(direct||!app.enabled||!app.permissions.invoke||!job||job.pending)return;
      // Turning the app off erases the inputs, but leaves this request's identity.
      const [,,name,version]=JSON.parse(key);
      if(key!==callKey(app,{name,version}))return;
      const ready=()=>live(token)&&calls.get(key)===job&&!job.pending&&app.enabled&&app.permissions.invoke;
      if(job.again){
        const {body,tool,operationIdentity}=job.again;
        bar.append(div("actions",button("Review again",()=>{
          if(ready()&&job.again)push({kind:"tool",title:"Review request",app,tool,review:body.arguments,retry:job,operationIdentity},true);
        },"ap-primary"),check));
      }else main.append(hint("Your inputs were cleared. Cancel this request to use the form again."));
      main.append(hint("Cancelling won’t undo a request Studio already received."),button("Cancel pending request",cancel));
      async function cancel(){
        if(!ready())return;
        job.pending=true;
        replaceContent(status("Cancelling…"));bar.replaceChildren();
        try{
          const {item}=await host.api({action:"cancel_pending",...identity(app),request_id:source});
          if(calls.get(key)!==job)return;
          if(sameReceipt(item,app,source)&&["cancelled","succeeded"].includes(item.state))calls.delete(key);
          if(live(token))push({kind:"result",title:app.name,app,source,checked:item},true);
        }catch(e){
          if(!live(token))return;
          const warning=status(definite(e)?message(e):"Cancellation is unconfirmed. The original request may still arrive.");
          if(!definite(e))warning.classList.add("ap-pending-receipt");
          replaceContent(warning);
          bar.append(check);recoverFocus(check);
        }finally{
          settle(job);
        }
      }
      return;
    }
    if(app.native&&r.state==="cancelled"&&sameReceipt(r,app,source)){
      for(const [key,value] of calls)if(value.request_id===source)calls.delete(key);
      main.append(heading("Cancelled before processing"),hint("Studio won’t process this request if it arrives later."));
      const form=["app","tool"].includes(stack.at(-2)?.kind);
      bar.append(button(form?"Return to form":"Back to receipts",back));
      return;
    }
    if(r.state!=="unconfirmed"&&(!app.native||r.state==="succeeded")){
      for(const [key,value] of calls)if(value.request_id===source)calls.delete(key);
    }
    if(app.native&&r.state==="succeeded"){
      const change=r.effect==="change";
      main.append(div("private",icon(change?"ok":"lock"),change?"Request received":direct?"Private response":"Private receipt"),
        hint(line(appSource(app),label(r.tool),when(r.updated),receiptRef(r))));
      if(direct)main.append(resultBody(r,sameReceipt(r,app,source)?choice=>{
        if(!live(token)||!app.enabled||!app.permissions.invoke)return;
        const tool=choice.tool;
        push({kind:"tool",title:tool.effect==="change"?"Review change":app.name,app,tool,choice,picked:true});
      }:null));
      else if(change)main.append(heading(r.summary?"Submitted “"+r.summary+"”":"Request received"));
      else main.append(heading(r.summary||"Request processed"));
      main.append(hint(change?"This confirms the request. Check the app for current progress.":
        direct?"Studio saves the receipt only. Open a fresh view for current details.":
        "This receipt contains status only. Open a fresh view for current details."));
      const open=()=>push({kind:"app",title:app.name,app:app.id});
      const previous=stack.at(-2);
      bar.append(!change&&["app","tool"].includes(previous?.kind)?
        button("Open fresh view",back):button("Open app",open));
      return;
    }
    // History observes a saved result, not a fresh operation. Keep that
    // provenance visible alongside its unchanged privacy and timestamp.
    main.append(div("private",icon("lock"),v.savedResult&&r.state==="succeeded"?"Saved result · Only you in Studio":"Only you in Studio"),
      hint(line(appSource(app),when(r.updated),app.native&&receiptRef({request_id:source}))));
    if(r.state!=="succeeded"){
      const copy={
        unconfirmed:r.fresh?"Confirm your sign-in in Settings, then check this receipt again.":
          app.native?"Studio may have received your request. Check its receipt before taking further action.":
          "The app may have received this request. Check the original receipt without sending it again.",
        failed:"The app couldn’t finish this request. Go back to check your inputs.",
        withheld:"The result isn’t available. Check the original receipt before taking another action."
      };
      main.append(heading(stateName[r.state]||"Unavailable"),hint(copy[r.state]||copy.withheld));
      if(r.state!=="failed")main.append(button("Check receipt",()=>paint(),"ap-retry"));
      else recoverFocus(top.firstElementChild);
      return;
    }
    offerProvider(main,app,r,{source});
    main.append(resultBody(r,null,!app.native&&!r.native&&r.request_id===source&&r.app===app.id&&r.revision===app.revision));
    const actions=div("actions");
    if(r.present&&app.permissions.present&&origin.destination&&!origin.readOnly&&!lostDigits(r)){
      const share=button("Share…",()=>push({kind:"preview",title:"Review sharing",app,source}),"ap-primary");
      share.dataset.returnKey="share";actions.append(share);
    }
    const previous=stack.at(-2);
    if(["app","tool"].includes(previous?.kind))
      actions.append(button(previous.hasInputs?"Change inputs":"Back to operation",back));
    if(actions.childElementCount)bar.append(actions);
    if(!r.present||!app.permissions.present)main.append(hint("This result is private. Sharing isn’t available."));
    else if(!origin.destination||origin.readOnly)main.append(hint("To share, open My results from a conversation you can post in."));
  }

  function stopProvider(){
    providerView?.close();
    providerView=null;
    main.classList.remove("ap-view");
  }
  function offerProvider(container,app,entry,target,tool,invite){
    if(!entry.provider_view||!entry.provider_stamp||app.native)return;
    const ref={...identity(app),...target,...formRef(invite),provider_stamp:entry.provider_stamp};
    const open=button("Open interactive view",()=>{
      if(!open.isConnected||open.disabled)return;
      push({kind:"provider",title:app.name,provider:app,ref,tool,invite});
    });
    open.dataset.returnKey="provider";
    open.ariaDescription=appSource(app);
    const link=div("view-link",open,hint(invite?"Use the provider’s layout":"Provided by "+appSource(app)));
    if(tool)container.firstElementChild.after(link);
    else container.append(link);
  }
  function providerStopped(view,text,retry=false){
    const prior=document.activeElement,owned=current()===view&&live(serial)&&(main.contains(prior)||bar.contains(prior));
    const reveal=owned&&elementPlacement(prior)?.full;
    ++serial;
    view.opened=false;
    stopProvider();
    const warning=status(text);warning.classList.add("ap-provider-recovery");
    replaceContent(warning);
    const exit=button("Back to Studio",back);
    bar.replaceChildren(exit);
    if(retry)bar.append(button("Open again",()=>paint()));
    // Never take over a different conversation or an external editor when
    // retiring a private view. Only its actual removed focus needs a fallback.
    if(owned&&[prior,document.body].includes(document.activeElement)&&!prior.getClientRects().length){
      exit.focus({preventScroll:true});
      if(reveal&&!elementPlacement(exit)?.full)exit.scrollIntoView({block:"nearest",behavior:"instant"});
    }
  }
  function providerReceipt(v){
    const record=v.submission,token=serial;
    if(!record||record.refusal){
      providerStopped(v,"Request declined. Check the current form before trying again.");
      return;
    }
    if(bar.querySelector("[data-provider-receipt]"))return;
    const open=button("Check receipt",()=>{
      if(live(token)&&!record.pending&&!record.refusal)showReceipt(v.provider,record.request_id,null,true);
    },"ap-primary");
    open.dataset.providerReceipt="";
    const receiptCopy="Check the receipt to see whether this request finished. This won’t run it again.";
    const note=status(receiptCopy);
    note.classList.add("ap-provider-recovery");
    replaceContent(div("identity",logo(v.provider.name),div("copy",node("strong","",appSource(v.provider)),
      hint(v.tool.title||label(v.tool.name)))),heading("Private request"),note);
    bar.replaceChildren(button("Back to Studio",back),open);
    if(record.pending){
      open.disabled=true;
      progressInStatus(note,"Submitting…","Still waiting. Your request won’t be sent again.");
      record.resume=()=>{
        if(!live(token)||!bar.contains(open))return;
        if(record.refusal){providerReceipt(v);return;}
        note.textContent=receiptCopy;
        open.disabled=false;
      };
    }
  }
  async function providerPage(v,token){
    const {provider:app,ref,tool,invite}=v,liveView=()=>live(token);
    const key=tool&&callKey(app,tool);
    const receipt=request_id=>showReceipt(app,request_id,null,true);
    const waiting=key&&calls.get(key);
    if(waiting){
      v.submission=waiting;
      return providerReceipt(v);
    }
    v.opened=true;
    try{
      if(!liveView())return;
      const [renderer,resource]=await Promise.all([import("./app-view.js"),host.api({action:"view",...ref})]);
      if(checking)await currentAccess(token);
      if(!liveView())return;
      if(resource.app!==app.id||resource.revision!==app.revision||!resource.html||
         (tool&&(resource.tool!==tool.name||resource.version!==tool.version)))throw Error();
      const recheck=async()=>{
        await currentAccess(token,true);
        return liveView()&&v.verified===accessRead;
      };
      providerView=renderer.present({main,bar,resource,tool,source:appSource(app),active:liveView,submit,recheck,receipt,restoreControlFocus,exit:back});
    }catch(e){
      if(liveView())providerStopped(v,definite(e)?message(e):
        "Couldn’t open the interactive view. You can still use Studio.",!definite(e));
    }
    async function submit(args){
      if(!tool||!liveView())return;
      const before=v.interrupted;
      if(invite){
        try{await checkForm(invite);}
        catch(e){
          if(!liveView())return;
          if(!definite(e))return {suspended:true};
          providerStopped(v,"Check the current form in chat before continuing.");
          return;
        }
      }
      if(checking)await currentAccess(token);
      if(!liveView())return;
      if(v.interrupted!==before)return {suspended:true};
      if(calls.has(key))return {requestId:calls.get(key).request_id};
      const requestId=id(),record={key,request_id:requestId,pending:true};
      // Tab visibility destroys the frame, but the current opening still
      // follows this exact operation through a response, refusal or loss.
      v.submission=record;
      calls.set(key,record);
      try{
        const {item}=await host.api({action:"call",...ref,arguments:args,request_id:requestId});
        if(!item||item.request_id!==requestId||item.app!==app.id||item.revision!==app.revision||
           item.tool!==tool.name||item.version!==tool.version)throw Error();
        if(calls.get(key)!==record)return;
        if(item.state!=="unconfirmed")calls.delete(key);
        settle(record);
        if(checking)await currentAccess(token);
        if(!liveView())return;
        return {item,requestId};
      }catch(e){
        if(calls.get(key)!==record)return;
        const refused=definite(e)&&e.status!==409;
        if(refused)calls.delete(key);
        if(invite&&e.status===410)record.closed={event:invite.event,stamp:invite.stamp};
        settle(record,refused?e:null);
        if(invite&&e.status===410&&liveView()){
          providerStopped(v,message(e));return;
        }
        return refused?{refused:true}:{requestId};
      }
    }
  }

  async function preview(v,token){
    const {app,source}=v,{destination}=origin;
    if(!destination||origin.readOnly)return;
    const base={...identity(app),source,destination};
    const [view,{item}]=await Promise.all([
      host.api({action:"preview",...base}),
      v.blank?{}:host.api({action:"receipt",...identity(app),request_id:source})
    ]);
    if(!live(token))return;
    if(v.blank?view.form!==true:item.state!=="succeeded"||!item.present||item.summary!==view.title||lostDigits(item)){
      main.append(hint("This result is no longer available to share."));return;
    }
    main.append(div("audience ap-review-audience",hint("Share as yourself with"),heading(view.audience)),hint(line(app.name,appSource(app))));
    const key=JSON.stringify([app.id,app.revision,source,destination.thread,destination.root]);
    const saved=sends.get(key);
    const previous=!saved&&view.post_id!==v.separate&&view.previous;
    const controls=div("segments"),help=hint(),notice=status(),send=button("",publish,"ap-primary");
    let mode=v.blank?"form":saved?.body.mode||previous?.mode||(v.stamp===view.stamp&&v.mode)||"snapshot";
    v.stamp=view.stamp;
    function select(value){
      v.mode=mode=value;
      for(const [i,b] of Array.from(controls.children).entries())b.ariaPressed=String(i===(value==="live"?1:0));
      if(v.blank){
        send.textContent="Share form";
        help.textContent="Only the blank form is shared. People with access can fill it privately. Your inputs and results stay out of the chat.";
        return;
      }
      send.textContent=value==="live"?"Share live poll":"Share snapshot";
      help.textContent=value==="live"?"Share this result and let people vote on its options in Studio. Votes update this message.":
        "Share a fixed copy of this result. Later private runs won’t change it.";
    }
    if(!v.blank&&view.choices?.length){
      controls.append(segment("Snapshot","snapshot",mode,()=>select("snapshot")),
        segment("Live poll","live",mode,()=>select("live")));
      main.append(controls);
    }
    select(mode);
    // A second tap where "Share…" opened this view must not publish. Keep
    // the reviewed destination visible even below a long structured result.
    const recipient=node("span","ap-destination","To "+view.audience);
    recipient.title=view.audience;
    recipient.tabIndex=0;recipient.setAttribute("role","region");recipient.setAttribute("aria-label","Reviewed destination");
    // A reauthorized preview restores only the same reviewed destination,
    // never a changed audience, result or confirmation stamp.
    recipient.dataset.returnKey=JSON.stringify(["reviewed-destination",key,view.stamp,view.audience]);
    const confirmation=div("confirmation",recipient,send);
    if(v.blank){
      main.append(heading(view.title));
      // The authorized caption can be identical for two forms. Preserve
      // the exact operation key that distinguished this reviewed selection.
      if(v.operationIdentity){
        const mark=node("bdi","ap-kind ap-operation-key",v.operationIdentity);
        mark.dir="ltr";main.append(mark);
      }
      main.append(help);
    }else main.append(help,resultBody(item));
    bar.append(confirmation,notice);
    // The pending view had no outer preview scrollport. A current header
    // control must remain in view when that scrollport becomes available.
    // The exact matching reviewed destination restores its own offset later.
    if(top.contains(document.activeElement))frame.scrollTop=0;
    function separate(){
      return button("Review a separate post",()=>{
        if(!live(token))return;
        sends.delete(key);
        // Review applies only to the same result, audience and last publication.
        v.separate=view.post_id;
        v.mode="snapshot";
        paint();
      },"ap-link");
    }
    function locked(record){
      for(const el of controls.children)el.disabled=true;
      const changed=record.body.stamp!==view.stamp;
      send.disabled=record.pending||changed;
      send.textContent=record.pending?"Sharing…":"Retry same share";
      if(!send.disabled)send.dataset.returnKey="retry-share";
      notice.textContent=record.pending?"Waiting for confirmation.":changed?
        "Delivery is unconfirmed and the audience changed. Check Shared before starting over. ":
        "Delivery is unconfirmed. Retry the same share to check or finish it without a duplicate.";
      if(changed&&!record.pending)notice.append(separate());
      if(!record.pending)recoverFocus(changed?notice.querySelector("button"):send);
    }
    function rejected(error){
      confirmation.remove();
      notice.replaceChildren(message(error)+" ",button("Check audience again",()=>paint(),"ap-link"));
      recoverFocus(notice.querySelector("button"));
    }
    if(previous){
      controls.remove();
      help.textContent=v.blank?"This blank form was already shared here.":mode==="live"?"Previously shared here as a live poll.":"Previously shared here as a snapshot.";
      send.textContent="Check previous share";
      send.disabled=!previous.request_id;
      notice.append(previous.request_id?"Checking won’t post again. ":"The result or audience changed. ",separate());
    }else if(saved){
      locked(saved);
      if(saved.pending)saved.resume=error=>{
        if(!live(token))return;
        if(error)return rejected(error);
        if(sends.get(key)===saved)return locked(saved);
        confirmation.remove();notice.textContent="Shared with the original audience.";
      };
    }
    async function publish(){
      if(!live(token)||send.disabled)return;
      const body={action:"share",...base,mode,stamp:view.stamp};
      if(previous){
        send.disabled=true;notice.textContent="Checking…";
        try{
          const {item}=await host.api({...body,request_id:previous.request_id,check_only:true});
          if(live(token))openCard(item,true);
        }catch(e){if(live(token))rejected(e);}
        return;
      }
      const job=sends.get(key)||{body:{...body,request_id:view.post_id||id()}};
      if(job.pending||job.body.stamp!==view.stamp)return;
      job.pending=true;sends.set(key,job);locked(job);
      try{
        const {item:card}=await host.api(job.body);
        if(sends.get(key)!==job)return;
        sends.delete(key);
        settle(job);
        if(live(token))openCard(card,true);
        host.changed?.(card);
      }catch(e){
        if(sends.get(key)!==job)return;
        if(definite(e))sends.delete(key);
        settle(job,definite(e)?e:null);
        if(!live(token))return;
        if(definite(e))rejected(e);
        else locked(job);
      }
    }
  }
  function openCard(c,justShared=false,launcher){
    const view={kind:"card",title:c.name,card:c,justShared};
    if(launcher)launch(view,launcher);
    else push(view,justShared);
  }
  function sameCard({event,destination,app,revision,mode,tool,version},row){
    return row?.event===event&&row.app===app&&row.revision===revision&&
      (mode!=="form"&&mode!=="interactive"||row.mode===mode&&
       (mode!=="form"||row.tool===tool&&row.version===version)&&
       row.destination.thread===destination.thread&&row.destination.root===destination.root);
  }
  async function currentCard(card){
    const {items}=await host.api({action:"shared",destination:card.destination,events:[card.event]});
    return items.find(row=>sameCard(card,row));
  }
  // Keep invitations distinct from personal directory calls. Studio checks
  // the reference again during discovery and at the dispatch boundary.
  function formRef(c){
    return c?{form_ref:{event:c.event,destination:c.destination,stamp:c.stamp}}:{};
  }
  async function checkForm(card){
    const c=await currentCard(card);
    if(!c?.can_fill||!c.stamp||c.stamp!==card.stamp)
      throw Object.assign(Error("This form changed. Reopen it from the chat."),{status:410});
  }
  // A private delivery receipt can change independently of the signed
  // question. Every other field must match before keeping an answer.
  function responseProjection({sent,...card}){return JSON.stringify(card);}
  function pollProjection({counts,updated,...card}){return JSON.stringify(card);}
  const cardUnavailable=e=>[401,403,404,409,410].includes(e?.status);
  // An event number alone is not permission to display a question. Keep
  // only ordering and destination here. A projection can be reused only
  // from a mounted reader of that exact message, never from an answer.
  function sameQuestion(scope,card){
    return scope&&card?.mode==="interactive"&&scope.event===card.event&&
      scope.thread===card.destination.thread&&scope.root===card.destination.root;
  }
  function superseded(card,order){
    const latest=questions.get(card.event);
    return sameQuestion(latest,card)&&latest.order>order;
  }
  function mountedQuestion(scope){
    if(scope.present)for(const [slot,render] of cards){
      if(!slot.isConnected||render?.confirmed!==scope)continue;
      const card=render?.question?.();
      if(sameQuestion(scope,card))return card;
    }
  }
  // After two reads disagree, confirm just that event once. A temporary
  // failure here cannot replace a newer successful read or its editor.
  async function recheck(v,scope){
    if(!v||v!==current()||!live(serial)||checking||scope.rechecking||!sameQuestion(scope,v.card))return;
    scope.rechecking=true;
    const token=serial,previous=v.card,order=questionRead();
    let next;
    try{next=await currentCard(previous);}
    catch(e){if(!cardUnavailable(e))return;}
    if(!live(token)||v!==current()||questions.get(scope.event)!==scope)return;
    updateInline(previous,next,order);
    refreshQuestion(v,next);
  }
  function updateInline(previous,next,order){
    if(previous.mode!=="interactive")return;
    const {event,destination:{thread,root}}=previous;
    paintQuestion({event,thread,root},next,order);
  }
  // The channel and its discussion can both display the same question,
  // even if the full reader has never been opened.
  function paintQuestion({event,thread,root},next,order){
    const scope={event,thread,root,order,present:!!next};
    questions.set(event,scope);
    if(!next)votes.delete(event);
    for(const slot of cards.keys()){
      if(!slot.isConnected||slot.dataset.appFull!=="false"||slot.dataset.appEvent!==String(event))continue;
      const rendered=cards.get(slot)?.question?.();
      if(rendered&&!sameQuestion(scope,rendered))continue;
      if(!next)cards.set(slot,null);
      if(host.paint)host.paint(slot,next);
      else if(next)card(slot,next);
      else slot.replaceChildren();
      // An unchanged projection keeps its existing editor and caret.
      cards.get(slot)?.confirmQuestion?.(scope);
    }
  }
  function ownsQuestionFocus(){
    return main.contains(document.activeElement)||bar.contains(document.activeElement);
  }
  function refreshQuestion(v,c){
    if(c&&cards.get(main.querySelector(".ap-slot"))?.refresh?.(c))return;
    const owned=ownsQuestionFocus(),title=top.querySelector(".ap-heading");
    replaceContent();bar.replaceChildren();
    if(c){
      if(title&&c.name!==v.title)title.textContent=title.title=v.title=c.name;
      presentCard(v,c);
    }
    else {
      votes.delete(v.card.event);dropResponse(v);delete v.projection;
      main.append(hint("This shared item is no longer available."));
    }
    if(owned)recoverFocus(title);
  }
  function updateQuestion(page,retained=[],orders){
    const v=current();
    function observe(post,order,checked=true){
      const event=post.id,latest=questions.get(event),next=post.app_card;
      const reading=v?.kind==="card"&&v.card.mode==="interactive"&&v.card.event===event&&live(serial);
      if(!reading&&!latest&&next?.mode!=="interactive")return;
      if(next&&(next.event!==event||latest&&!sameQuestion(latest,next)||reading&&!sameCard(v.card,next)))return;
      // A delayed chat page still owns the rest of the conversation. Keep
      // only the newer, confirmed question in its matching message row.
      if(latest&&order<=latest.order){
        if(order===latest.order)return;
        const card=mountedQuestion(latest);
        if(card&&!post.held&&!post.simulated)post.app_card=card;
        else delete post.app_card;
        if(reading&&JSON.stringify(next)!==JSON.stringify(card))recheck(v,latest);
        return;
      }
      if(!checked)return;
      if(latest)paintQuestion(latest,next,order);
      else updateInline(reading?v.card:next,next,order);
      // A confirmed question can precede the first full render. A page
      // that omits this post provides no information about it.
      if(reading&&order>=v.opened)refreshQuestion(v,sameCard(v.card,next)?next:null);
    }
    const order=questionRead(page);
    if(page.root)observe(page.root,order);
    for(const post of page.items){
      orders?.set(post,{order,checked:true});
      observe(post,order);
    }
    // A participant can have older posts mounted outside this page. They
    // keep the order of their own read, even when rendered together.
    for(const post of retained){
      const earlier=orders?.get(post);
      if(earlier&&earlier.order!==order)observe(post,earlier.order,earlier.checked);
    }
  }
  function presentCard(v,c){
    if(c.mode==="interactive"){
      // A hidden full card keeps only its existing local editor map. Never
      // restore fields until this exact current projection is reauthorized.
      const projection=responseProjection(c);
      if(v.projection!==projection||!c.can_respond)dropResponse(v);
      v.card=c;v.projection=projection;
    }
    if(v.justShared)main.append(div("private",icon("ok"),"Shared in chat"));
    const provenance=hint(line("Shared by "+c.author,c.audience)),reference=sharedEventReference(c);
    if(reference){
      const marker=node("bdi","",reference);marker.dir="ltr";
      provenance.append(" · ",marker);
    }
    main.append(provenance);
    const slot=div("slot");main.append(slot);
    card(slot,c,true,v);
  }
  async function detail(v,token){
    const previous=v.card,interactive=previous.mode==="interactive";
    const read=interactive?questionRead():0;
    if(interactive)v.opened=read;
    const relevant=()=>live(token)&&(!interactive||!superseded(previous,read));
    let c;
    try{c=await currentCard(previous);}
    catch(e){
      if(!relevant())return;
      if(cardUnavailable(e))updateInline(previous,null,read);
      throw e;
    }
    if(!relevant()){
      if(interactive&&live(token)&&superseded(previous,read))recheck(v,questions.get(previous.event));
      return;
    }
    updateInline(previous,c,read);
    if(interactive){refreshQuestion(v,c);return;}
    if(!c){
      dropResponse(v);main.append(hint("This shared item is no longer available."));return;
    }
    presentCard(v,c);
    if(c.mode==="interactive")return;
    if(c.can_enable){
      // Only a deliberate visit opens the catalog. A second action is
      // required to enable the app and Back reads the current card again.
      const review=button("Review app access",()=>push({kind:"app",app:c.app,title:c.name,fromCard:c}));
      review.ariaDescription=appSource(c);
      bar.append(hint(c.mode==="form"?"This app is off for you. Review access to fill this form.":
        "This app is off for you. Enable it to see the shared details."),review);
      return;
    }
    if(c.mode==="form"?!c.can_fill:c.data==null&&!c.choices)return;
    // A focused result can be pinned directly. Read permitted catalog
    // metadata only here. Rendering the timeline never visits an app.
    let app,before;
    try{
      // Back can open another post while a preference is saving. As in
      // checkAccess, settle from a current read before exposing the action.
      do{
        before=settingsChange;
        app=await lookup(c.app);
        if(!relevant())return;
      }while(before!==settingsChange);
    }catch(e){if(live(token))main.append(hint(message(e)));return;}
    if(app.revision!==c.revision||!app.enabled||!app.permissions.invoke)return;
    v.pinApp=app;
    pinControl(app);
    if(c.mode==="form"){
      if(!app.native)bar.append(button("Open private form",()=>push({kind:"tool",title:app.name,app,
        tool:{name:c.tool,version:c.version},invite:c}),"ap-primary"));
      return;
    }
    offerProvider(main,app,c,{event:c.event,stamp:c.stamp});
    const open=button("Open app privately",()=>openApp(app));
    open.dataset.returnKey="open-app";
    open.ariaDescription=appSource(c);
    bar.append(open,hint("Your private runs won’t change this post."));
  }

  function formButton(c,box,notice,open){
    const toggle=button("Fill privately",fill,"ap-open");
    toggle.dataset.returnKey="fill-card";toggle.ariaExpanded="false";
    open.addEventListener("click",hide);
    function hide(){
      toggle.ariaExpanded="false";toggle.textContent="Fill privately";
      box.querySelector(".ap-inline")?.remove();
    }
    async function fill(){
      if(toggle.ariaDisabled==="true")return;
      if(toggle.ariaExpanded==="true")return hide();
      if(current()?.invite?.event===c.event)close();
      const context=host.origin(toggle),start=serial;
      const active=()=>toggle.isConnected&&valid(context)&&serial===start;
      if(!active()||context.destination?.thread!==c.destination.thread)return;
      // Keep a real focus target during the read. Disabling the button
      // would move focus to the body, indistinguishable from leaving it.
      toggle.focus({preventScroll:true});
      toggle.ariaDisabled="true";
      progressInStatus(notice,"Checking form…","Still checking this form…");
      try{
        const {app,item}=await host.api({action:"describe",app:c.app,revision:c.revision,tool:c.tool,
          version:c.version,...formRef(c)});
        if(!active())return;
        if(app?.id!==c.app||app.revision!==c.revision||app.native||!app.enabled||!app.permissions.invoke){
          notice.textContent=unavailable;return;
        }
        if(item.name!==c.tool||item.version!==c.version){notice.textContent=unavailable;return;}
        const key=callKey(app,item,context.destination);
        const view={kind:"tool",title:app.name,app,tool:item,prepared:item,invite:c};
        notice.textContent="";
        function fullForm(){
          if(document.activeElement===toggle)return launch(view,toggle);
          // Opening a panel would interrupt the user's next edit. A new
          // click checks the current post again before showing the form.
          toggle.textContent="Open private form";
          notice.textContent="This form opens in the Apps panel.";
        }
        if(calls.has(key)||Object.keys(item.inputSchema?.properties||{}).length>4)return fullForm();
        const draft=draftFor(app,key,null,c);
        const {form,run}=draftForm(app,item,draft,args=>{
          if(!form.isConnected)return;
          hide();
          if(!valid(context)||draftFor(app,key,null,c)!==draft){
            notice.textContent="Reopen the form to check access.";return;
          }
          launch({...view,inlineArgs:args},toggle);
        });
        if(!run)return fullForm();
        toggle.ariaExpanded="true";toggle.textContent="Hide form";
        form.addEventListener("focusout",e=>{
          const field=e.target;
          draft.focus=field.dataset.returnKey;
          draft.caret=field.selectionStart!=null?[field.selectionStart,field.selectionEnd,field.selectionDirection]:null;
        });
        box.append(div("inline",form,run));
        if(document.activeElement===toggle){
          const prior=Array.from(form.elements).find(el=>draft.focus&&el.dataset.returnKey===draft.focus);
          (prior||form.querySelector("input,select")||toggle).focus();
          if(prior&&draft.caret&&prior.selectionStart!=null)prior.setSelectionRange(...draft.caret);
        }
      }catch(e){if(active())notice.textContent=message(e);}
      finally{
        toggle.removeAttribute("aria-disabled");
        if(!active())notice.textContent="";
      }
    }
    return toggle;
  }
  // Opening People or a thread retires the panel but may leave the same
  // inline card in place. Recheck its source and current audience.
  function sameInlineSource(slot,bound){
    if(!bound.destination||slot.dataset.appFull==="true"||!slot.isConnected)return false;
    const now=host.origin(slot);
    return valid(now)&&now.source===bound.source&&now.revision===bound.revision&&
      now.readOnly===bound.readOnly&&now.destination?.thread===bound.destination.thread&&
      now.destination?.root===bound.destination.root;
  }
  // An inline card receives only the current chat projection. Reading or
  // voting on it never calls a provider. Reuse the same ID after a lost ACK.
  function card(slot,c,full=false,view){
    // A chat draw can register several slots in a detached fragment before
    // inserting any of them. Prune once the current draw has finished.
    if(!pruning){
      pruning=true;
      queueMicrotask(()=>{
        for(const el of cards.keys())if(!el.isConnected)cards.delete(el);
        // Retire ordering metadata along with its reader and inline row.
        if(questions.size){
          const visible=new Set([...cards.keys()].map(el=>Number(el.dataset.appEvent)));
          for(const event of questions.keys())
            if(!visible.has(event)&&current()?.card?.event!==event)questions.delete(event);
        }
        pruning=false;
      });
    }
    if(!full&&c.mode==="live"&&cards.get(slot)?.refresh?.(c))return;
    const entry=session;
    let observed=votes.get(c.event);
    slot.dataset.appEvent=String(c.event);
    slot.dataset.appStamp=c.stamp;
    slot.dataset.appFull=String(full);
    if(c.mode==="interactive")return interactiveCard(slot,c,full,entry,view);
    const livePoll=c.mode==="live",blank=c.mode==="form";
    const source=appSource(c),reference=livePoll||c.mode==="snapshot"?sharedEventReference(c):"";
    const header=div("card-head",logo(c.name),div("copy",node("strong","",c.name),node("small","",source)),
      node("span",livePoll?"ap-live":"ap-snapshot",livePoll?"Live poll":blank?"Form":"Snapshot"));
    const box=div("card",header,full&&!blank?resultBody(c):node("p","ap-summary",c.summary));
    box.setAttribute("role","group");
    box.ariaLabel=line(c.name,source,"Shared by "+c.author,c.audience,reference);
    if(!full){
      const provenance=hint(c.destination?.thread.startsWith("owner:")?c.audience:line(c.author,c.audience));
      if(reference){const marker=node("bdi","",reference);marker.dir="ltr";provenance.append(" · ",marker);}
      box.append(provenance);
    }
    const notice=status(),options=[],time=node("small","",when(c.updated));
    const pollChoices=(livePoll&&c.choices||[]).map((label,id)=>({id,label}));
    // Keep the exact voting index; only distinguish labels a reader cannot tell apart.
    const pollMarks=identitySuffixes(pollChoices,a=>a.label,a=>"Option "+(a.id+1));
    const pollLabel=index=>line(authoredDisplayName(c.choices[index]),pollMarks.get(index));
    if(pollChoices.length){
      const opts=div("choices");
      c.choices.forEach((title,index)=>{
        const b=button("",()=>vote(c.choice===index?null:index),"ap-choice"),choice=node("span");
        const mark=pollMarks.get(index);
        if(mark){
          const name=authoredDisplayName(title);
          if(name)choice.append(node("bdi","",name)," · ");
          const marker=node("bdi","",mark);marker.dir="ltr";choice.append(marker);
        }else choice.textContent=title;
        b.append(choice,node("strong"));
        b.dataset.returnKey="vote:"+c.event+":"+index;
        options.push(b);opts.append(b);
      });
      box.append(opts);
    }else if(livePoll)notice.textContent="Only the shared summary is available.";
    if(!full){
      const open=button("Open",e=>{if(session===entry)openCard(c,false,e.currentTarget);},"ap-open");
      open.dataset.returnKey="open-card";open.ariaDescription=line(source,reference);
      if(blank&&c.can_fill)box.append(div("foot",formButton(c,box,notice,open),open));
      else box.append(div("foot",time,open));
    }
    box.append(notice);slot.replaceChildren(box);
    // Reader ownership belongs to this mounted poll. A peer's tally update
    // changes neither our choice nor the status our keyboard visit is on.
    if(!full&&options.length)renderVote.refresh=next=>{
      if(entry!==session||box.parentNode!==slot||pollProjection(next)!==pollProjection(c))return false;
      c=next;observed=votes.get(c.event);
      time.textContent=when(c.updated);
      showCounts();
      return true;
    };
    cards.set(slot,renderVote);
    renderVote();
    // Each mounted surface owns its latest authorized projection. Finishing
    // an operation releases its controls even if that projection changed.
    function showCounts(){
      for(const [index,b] of options.entries()){
        b.lastChild.textContent=c.counts[index];
        b.ariaLabel=line(pollLabel(index),String(c.counts[index])+" votes",c.choice===index?"Withdraw vote":"Vote",source,reference);
      }
    }
    function renderVote(attempt,item,error){
      if(!options.length)return;
      const same=attempt?.body.stamp===c.stamp;
      if(same&&item){
        if(!item.choices?.length)return card(slot,item,full);
        let counts=item.counts;
        if(observed===attempt&&!(item.updated>c.updated)){
          // A peer vote can change totals without changing our stamp.
          // Preserve that read and apply just the confirmed personal delta.
          counts=[...c.counts];
          if(c.choice!=null)counts[c.choice]--;
          if(item.choice!=null)counts[item.choice]++;
        }
        c={...c,counts,choice:item.choice,stamp:item.stamp,updated:Math.max(c.updated||0,item.updated||0)};
        slot.dataset.appStamp=c.stamp;time.textContent=when(c.updated);
      }
      showCounts();
      const job=votes.get(c.event),changed=job&&job.body.stamp!==c.stamp;
      const disabled=!!job&&(job.pending||!changed);
      for(const [index,b] of options.entries()){
        const selected=c.choice===index;
        // A press started while saving cannot become a new vote or
        // withdrawal when the acknowledgement enables this same button.
        setButtonDestination(b,JSON.stringify([c.stamp,selected,disabled]));
        b.ariaPressed=String(selected);
        b.ariaDisabled=String(disabled);
      }
      notice.textContent="";
      if(job?.pending)notice.textContent="Saving vote…";
      else if(changed)notice.textContent="Poll changed. "+(c.choice==null?"No vote is selected.":"Your current choice is "+pollLabel(c.choice)+".");
      else if(job){
        const retry=button("Retry same vote",e=>vote(job.body.choice,job,e.currentTarget),"ap-link");
        retry.ariaDescription=line(source,reference);
        retry.dataset.returnKey="retry-vote:"+c.event;
        notice.append("Vote unconfirmed. ",retry);
      }else if(same&&error)notice.textContent=error;
      else if(c.choice!=null)notice.textContent="Select your choice again to withdraw your vote.";
    }
    async function vote(choice,retry,trigger){
      const context=host.origin(slot),stamp=c.stamp;
      const prior=votes.get(c.event);
      if(entry!==session||!slot.isConnected||cards.get(slot)!==renderVote||prior?.pending||!valid(context))return;
      if(retry?retry!==prior||retry.body.stamp!==stamp:prior?.body.stamp===stamp)return;
      if(context.readOnly){notice.textContent="This conversation is read-only.";return;}
      const job={pending:true,body:retry?.body||{action:"vote",event:c.event,stamp,choice,request_id:id()}};
      function mounted(){
        if(valid(context))return true;
        for(const inline of cards.keys()){
          if(inline.dataset.appEvent===String(c.event)&&inline.dataset.appStamp===stamp&&sameInlineSource(inline,context))return true;
        }
        return false;
      }
      const index=choice??c.choice;
      const reader=trigger&&ownedReader(trigger,{
        port:notice.closest(".ap-scroll,#messages,.discussion-list,.ph-feed")||document.scrollingElement,
        current:()=>entry===session&&slot.isConnected&&cards.get(slot)===renderVote&&valid(context)
      });
      const begin=()=>{votes.set(c.event,job);updateVotes(job);};
      // Retry is removed when the status changes to Saving vote. Park only
      // this keyboard visit, not another copy of the poll or a newer draft.
      if(reader)reader.park(notice,begin);else begin();
      const currentPoll=()=>slot.dataset.appEvent===String(c.event)&&slot.dataset.appStamp===stamp;
      function settleReader(same,target){
        if(!reader)return;
        const next=same&&target?.isConnected?target:slot.querySelector('[data-return-key="open-card"]')||box;
        if(next===box)box.tabIndex=-1;
        reader.handoff(next);
      }
      try{
        const {item}=await host.api(job.body);
        if(votes.get(c.event)!==job)return;
        const same=currentPoll(),authorized=mounted();
        reader?.beforeApply();
        votes.delete(c.event);
        updateVotes(job,authorized?item:null);
        settleReader(same&&authorized&&!!item?.choices?.length,options[index]);
        if(authorized)host.changed?.(item);
      }catch(e){
        if(votes.get(c.event)!==job)return;
        const same=currentPoll();
        reader?.beforeApply();
        job.pending=false;
        if(definite(e))votes.delete(c.event);
        updateVotes(job,null,definite(e)&&mounted()?message(e):"");
        if(reader)settleReader(same,notice.querySelector("button")||options[index]);
        else if(same)recoverFocus(slot.querySelector("[role=status] button")||slot.querySelector(".ap-choice"));
      }finally{
        reader?.close();
        if(reader)notice.removeAttribute("tabindex");
      }
    }
  }
  // A generic attachment submits one answer to its signed author. No app
  // lookup, tool execution, provider view, or room-visible form result.
  function interactiveCard(slot,c,full,entry,view){
    if(cards.get(slot)?.refresh?.(c))return;
    const choices=c.actions||[],interactive=!!choices.length;
    // The signed IDs select the responses. Keep authored labels unless two
    // choices look alike; then make their exact IDs visible in both places.
    const suffixes=identitySuffixes(choices,a=>a.label,a=>a.id);
    function labelAction(el,action){
      const suffix=suffixes.get(action.id);
      if(!suffix)return;
      const name=authoredDisplayName(action.label),text=node("span");
      if(name)text.append(node("bdi","",name)," · ");
      const marker=node("bdi","",suffix);marker.dir="ltr";text.append(marker);
      el.replaceChildren(text);
    }
    const header=div("card-head",logo(c.name),div("copy",node("strong","",c.name),
      node("small","",c.author)),node("span","ap-snapshot",interactive?"Interactive":"Read-only"));
    const box=div("card",header,resultBody(c),hint(c.audience));
    box.setAttribute("role","group");box.ariaLabel=line(c.name,"Shared by "+c.author);
    const actions=div("choices"),editor=div("inline"),notice=status(),buttons=[];
    const readerPort=()=>notice.closest(".ap-scroll,#messages,.discussion-list,.ph-feed");
    const receiptOwner=Symbol();
    let sent=c.sent===true,editing=null,answer=null;
    if(interactive)box.append(actions,editor,notice);
    if(!full){
      const open=button("Open",e=>openCard(c,false,e.currentTarget),"ap-open");
      open.dataset.returnKey="open-card";box.append(open);
    }
    slot.replaceChildren(box);
    const bound=host.origin(slot);
    const attached=()=>entry===session&&slot.isConnected&&cards.get(slot)===render&&
      (currentSource(bound)||sameInlineSource(slot,bound));
    const mounted=()=>!document.hidden&&attached();
    for(const action of choices){
      const b=button(action.label,()=>choose(action,b),"ap-choice");labelAction(b,action);
      b.dataset.returnKey="response:"+action.id;buttons.push(b);actions.append(b);
    }
    const projection=view?.projection??responseProjection(c);
    // An uncertain send belongs only to its original question. Never offer
    // its Retry button beside a replacement that reused the event number.
    const previous=votes.get(c.event);
    if(previous?.question&&previous.question!==projection)votes.delete(c.event);
    render.deferred=()=>!!answer?.draft&&!answer.sending&&!editing;
    render.confirmQuestion=scope=>{
      render.confirmed=scope;
      // A background redraw can replace the row. Show retained inputs only
      // after a fresh read confirms the same question in a visible reader.
      if(render.deferred()&&mounted()){restoreAnswer(answer);render();}
    };
    render.confirmQuestion(questions.get(c.event));
    render.question=()=>sent&&!c.sent?{...c,sent:true}:c;
    if(!full){
      render.hasDraft=()=>slot.isConnected&&responseDirty(answer);
      render.discardDraft=clearEditor;
      // A refused answer still needs its explanation after a redraw,
      // even when its values match the defaults and need no discard prompt.
      render.answer=()=>(answer?.sending||answer?.refusal||render.hasDraft())?answer:null;
      render.restoreAnswer=restored=>{if(!answer)restoreAnswer(restored);};
    }
    render.refresh=next=>{
      if(!attached()||projection!==responseProjection(next))return false;
      // The full reader may outlive its inline launcher. A successful
      // read also confirms a reused editor, including receipt-only changes.
      render.confirmQuestion(questions.get(c.event));
      // This flag confirms a prior answer, never a particular pending
      // request. Preserve its Retry, the editor, selection and launcher.
      if(next.sent===true&&!sent){
        sent=true;
        editing?.fields.responseState?.(sent,!!editing.fields.run.disabled);
        if(!notice.textContent)notice.textContent=editing?
          "Another response was sent. Your draft is unsent.":"You already sent a response.";
      }
      return true;
    };
    cards.set(slot,render);
    render();
    if(view?.responseDraft)restoreAnswer(view.responseDraft);
    function restoreAnswer(restored){
      const index=choices.findIndex(action=>action.id===restored.action),context=host.origin(slot);
      // A passive repaint can replace the row while its send is in flight.
      // The exact reader keeps the answer but displays no submitted fields.
      if(!restored.draft||index<0||!attached()||bound.readOnly||context.readOnly||!c.can_respond||
         restored.revision!==context.revision||restored.revision!==bound.revision||restored.projection!==projection){
        if(answer===restored)answer=null;
        dropResponse(view);return;
      }
      if(restored.sending){
        if(votes.get(c.event)?.response===restored)answer=restored;
        else dropResponse(view);
      }else if(document.hidden){
        answer=restored;render();
      }else choose(c.actions[index],buttons[index],restored);
    }
    function focus(control,reveal=true){
      if(mounted()&&control?.getClientRects().length){
        control.focus({preventScroll:true});
        if(reveal)control.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
      }
    }
    function choose(action,trigger,restored){
      const job=votes.get(c.event),context=host.origin(slot);
      if(!mounted()||context.readOnly||!c.can_respond||job&&!job.done&&!restored)return;
      if(editing&&answer.action===action.id&&editing.fields.form.isConnected){
        focus(editing.fields.form.querySelector("input,select,textarea")||editing.fields.run);
        return;
      }
      if(editing?.fields.form.isConnected&&responseDirty(answer)){
        notice.textContent="Finish or cancel this response before choosing another.";
        // Reveal the warning and its action together. If both cannot fit,
        // keep Cancel in reach. A tap need not focus the choice in WebKit.
        notice.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
        focus(editing.cancel);
        return;
      }
      if(job?.done&&!restored)votes.delete(c.event);
      notice.style.minHeight="";notice.textContent=restored?.refusal||"";
      if(!restored)dropResponse(view);
      answer=restored||{action:action.id,draft:new Map(),revision:bound.revision,projection};
      if(view)view.responseDraft=answer;
      const fields=operationForm(null,{title:action.label,inputSchema:action.inputSchema},
        answer.draft,(values,run)=>{
          if(!fields.form.isConnected||!mounted()||run.disabled)return;
          // Match the signed response bound before removing the editable form.
          if(new TextEncoder().encode(JSON.stringify(values)).length>2000){
            notice.textContent="Choose a smaller answer.";return;
          }
          send(run,{action:"respond",event:c.event,stamp:c.stamp,button:action.id,values,request_id:id()});
        },null,{author:c.author,again:sent});
      labelAction(fields.form.firstElementChild,action);
      const cancel=button("Cancel",()=>{
        if(editing?.cancel!==cancel||!cancel.isConnected)return;
        const owned=editor.contains(document.activeElement);clearEditor();if(owned)focus(trigger);
      },"ap-link");
      editing={fields,cancel};
      editor.replaceChildren(fields.form);
      if(fields.run)editor.append(fields.run);
      editor.append(cancel);
      if(restored&&job)render();
      if(!restored&&document.activeElement===trigger)focus(fields.form.querySelector("input,select,textarea")||fields.run);
    }
    function clearEditor(){
      retireResponse(answer);answer=editing=null;dropResponse(view);editor.replaceChildren();render();
    }
    function render(attempt,item,error){
      const job=votes.get(c.event),prior=document.activeElement;
      // A retry can come from either copy of the card. Only the original
      // editor may recover a rejected answer, and only for this request.
      const own=answer&&attempt?.response===answer;
      const parked=receiptReader?.notice===notice&&receiptReader.job===attempt?receiptReader:null;
      function draw(){
        if(own&&!answer.draft){answer=null;dropResponse(view);}
        if(own&&answer?.refusal&&!document.hidden)restoreAnswer(answer);
        const blocked=!!job&&!job.done||render.deferred();
        buttons.forEach(b=>{
          setButtonDestination(b,blocked);
          b.disabled=!c.can_respond||blocked;
        });
        // Only the editor that submitted becomes a receipt. Another copy of
        // this card can have a different unsent answer, even for the same choice.
        if(job?.done)sent=true;
        editing?.fields.responseState?.(sent,blocked);
        if(!job){
          // Reattach a refused answer before handing off focus to its
          // notice so the reader sees the final layout.
          const other=editing&&attempt&&!own;
          notice.textContent=other?"Your draft is unsent. The other response was declined.":
            (editing&&answer.refusal||error)||(sent?"You already sent a response.":"");
          return notice;
        }
        if(!editing)editor.replaceChildren();
        else if(job.done||job.pending){
          notice.textContent=job.done?"Another response was sent. Your draft is unsent.":
            "Sending another response. Your draft is unsent.";
          return notice;
        }
        if(job.done||job.pending){
          notice.textContent=job.done?"Sent privately.":"Sending privately…";
          return notice;
        }
        const retry=button("Retry",e=>send(e.currentTarget,job.body,job),"ap-link");
        retry.ariaLabel=retry.title="Retry same response";
        const unclear=editing?"Your draft is unsent. Delivery of the other response is unconfirmed.":"Delivery unconfirmed.";
        notice.replaceChildren(node("bdi","",unclear+(job.limited?" Rate limited. Try again later.":""))," ",retry);
        return retry;
      }
      if(parked){
        // This exact attempt owns the receipt only until its first blur.
        parked.reader.beforeApply();
        // Replacing a pending notice can temporarily shorten the reader.
        // If focus should stay put, keep the same reading position too.
        const top=parked.port.scrollTop;
        parked.reader.handoff(draw(),()=>{parked.port.scrollTop=top;});
        releaseReceiptReader(attempt);return;
      }
      if(job===attempt&&job?.pending&&job.owner===receiptOwner&&attempt.body.stamp===c.stamp&&mounted()&&
         (editor.contains(prior)||prior!==notice&&notice.contains(prior))){
        const port=readerPort()||document.scrollingElement;
        const hold={job:attempt,notice,port};
        const contact=prior.matches("button:not(:focus-visible)")&&elementPlacement(prior);
        const reader=ownedReader(prior,{port,revealOrigin:contact?.visible,current:()=>receiptReader===hold&&mounted(),
          onResize:()=>{notice.style.minHeight="";}});
        if(reader){
          releaseReceiptReader();hold.reader=reader;receiptReader=hold;
          // The first status is empty and hidden. Populate it while the
          // editor still owns focus. A Retry already has a visible status:
          // park before replacing its focused child.
          const edge=contact?.visible?Math.max(contact.rect.top,contact.clip.top):null;
          // Reserve room for outward rounding when a fractional line box
          // would otherwise fill the reader to both edges.
          notice.style.minHeight=edge===null?"":Math.max(0,Math.min(contact.rect.bottom,contact.clip.bottom-1)-edge)+"px";
          if(!notice.textContent)notice.textContent="Sending privately…";
          reader.park(notice,()=>{
            draw();
            // Keep the visible part of a tapped button under its receipt
            // so a second tap cannot hit Open as the form shrinks.
            if(edge!==null&&document.activeElement===notice){
              const delta=notice.getBoundingClientRect().top-edge;
              if(delta<0)port.scrollTop+=Math.round(delta);
            }
          });return;
        }
      }
      draw();
    }
    async function send(control,body,retry){
      const prior=votes.get(c.event),context=host.origin(slot);
      // A surviving editor now explicitly offers a separate response. A
      // repeated press on a retired submitter cannot claim that editor.
      const another=prior?.done&&sent&&editing?.fields.run===control&&!control.disabled&&control.getClientRects().length;
      if(!mounted()||context.readOnly||(retry?prior!==retry||retry.pending:prior&&!another))return;
      if(!retry&&(!c.can_respond||body.stamp!==c.stamp))return;
      // WebKit can focus the surrounding reader, dialog or receipt on tap.
      // Hand this press to its button before the editor shrinks under it.
      const focused=document.activeElement;
      if(focused===notice||focused===readerPort()||focused===control.closest("dialog"))
        control.focus({preventScroll:true});
      // A retry can be launched elsewhere. It still belongs to the original
      // answer, never to an independent edit of the same question.
      if(!retry){answer.sending=true;delete answer.refusal;editing=null;}
      const job={pending:true,body,owner:receiptOwner,question:projection,response:retry?retry.response:answer};
      votes.set(c.event,job);updateVotes(job);
      try{
        const result=await host.api(body);
        if(votes.get(c.event)!==job||entry!==session)return;
        if(result.event!==c.event||result.submitted!==true)throw Error("Check the original receipt.");
        // Receipt contains no answer. Do not leave submitted values in DOM.
        retireResponse(job.response);
        votes.set(c.event,{body:{event:c.event},done:true});
        updateVotes(job);
      }catch(e){
        if(votes.get(c.event)!==job||entry!==session)return;
        job.pending=false;
        // A rate limit can stop a retry before its original receipt is
        // checked. Keep the exact response rather than offer a new send.
        job.limited=e.status===429;
        const refused=definite(e)&&!job.limited;
        if(refused){
          votes.delete(c.event);
          if([400,422].includes(e.status)&&job.response.draft){
            // The submitting row can be temporarily absent. Keep the reason
            // with its answer for the next authorized render of this reader.
            job.response.sending=false;
            job.response.refusal=message(e)||"Check your answer and try again.";
          }else retireResponse(job.response);
        }
        updateVotes(job,null,refused&&mounted()?message(e):"");
      }finally{releaseReceiptReader(job);}
    }
  }
  function updateVotes(job,item,error){
    for(const [slot,render] of cards){
      if(!slot.isConnected){cards.delete(slot);continue;}
      if(slot.dataset.appEvent===String(job.body.event))render?.(job,item,error);
    }
  }
  return {open,find,shared,catalog,card,updateQuestion,refresh,active:()=>!!current(),escape,close,clear,hasDraft,rememberResponses,needsResponseCheck,canReplace,canDiscard,
    tracksSettings:field=>!!controlReader&&body.contains(field)&&field===document.activeElement,
    keepsDirectoryReader:field=>directoryView(current())&&field===directorySearch()&&
      directoryReader?.element===field&&!directoryReader.full,
    relocateFocus(focus,setup){
      // The dialog briefly blurs on a dock change. Preserve the current
      // reader only for the synchronous transfer of this same control.
      movingFocus=focus;
      try{
        if(receiptReader&&receiptReader.notice===focus)return receiptReader.reader.relocate(setup);
        if(controlReader&&(body.contains(focus)||bar.contains(focus)))return controlReader.relocate(setup);
        return setup();
      }finally{
        movingFocus=null;
        if(focus===body&&body.getAttribute("role")==="region")fitReferenceReader();
        if(document.activeElement!==focus)stopControlReader();
      }
    },
    watchContacts(){
      const focused=focusedContact();
      if(!focused||!elementPlacement(focused)?.full)return;
      const port=contactPane();
      if(port)return watchFocusedReader(focused,{port,current:()=>focused.isConnected&&!!current()});
    },
    refreshMembers(reader){
      const focused=focusedContact(),placement=focused&&elementPlacement(focused);
      // A deliberate scroll survives subsequent polls until focus changes.
      const parked=contactScroll.snapshot();
      const reveal=!parked&&reader?.reveal()&&placement?.full;
      // The reader may have deliberately scrolled past a focused contact.
      // A newly disambiguated name can add lines above their current result.
      // Anchor a retained non-person result, rather than reveal the old action.
      let marker,offset;
      const edge=()=>body.getBoundingClientRect().top+body.clientTop;
      if(current()?.kind==="directory"&&body.contains(focused)&&placement&&!placement.full){
        const top=edge(),bottom=top+body.clientHeight;
        const rows=[...body.querySelectorAll(".ap-row[data-return-key]:not(.ap-person-result>.ap-row)")];
        marker=rows.find(row=>{const r=row.getBoundingClientRect();return r.top>=top-.5&&r.top<bottom;})||
          rows.find(row=>{const r=row.getBoundingClientRect();return r.bottom>top&&r.top<bottom;});
        if(marker)offset=marker.getBoundingClientRect().top-top;
      }
      if(current()?.author)setPanelHeading(top.querySelector(".ap-heading"),current());
      for(const input of host.root.querySelectorAll('input[role="combobox"]'))refreshMemberLookup(input);
      for(const control of host.root.querySelectorAll("button[data-contact]"))contactChecks.get(control)?.();
      if(marker&&body.contains(marker)&&document.activeElement===focused)
        body.scrollTop+=marker.getBoundingClientRect().top-edge()-offset;
      else if(reveal&&document.activeElement===focused&&!elementPlacement(focused)?.full)
        focused.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    }};
}
