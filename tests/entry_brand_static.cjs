const entryBrand=require('./support/entry_brand.cjs');
const cases=[];
for(const width of [280,320,480])for(const height of [180,340,640])for(const scale of [1,2,3])for(const forcedColors of ['none','active'])for(const font of ['system','DejaVu Sans'])
  cases.push({width,height,scale,forcedColors,font});
entryBrand(cases,({width,height,scale,font})=>height===340&&((width===320&&scale>1)||(width===280&&scale===3&&font==='DejaVu Sans')));
