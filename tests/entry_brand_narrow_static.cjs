const entryBrand=require('./support/entry_brand.cjs');
const cases=[];
for(const width of [240,280,320])for(const height of [118,180])for(const scale of [1,2,3])for(const forcedColors of ['none'])for(const font of ['system','DejaVu Sans'])for(const dir of ['ltr','rtl'])
  cases.push({width,height,scale,forcedColors,font,dir});
entryBrand(cases,({width,height,scale,font})=>width===240&&scale===3&&font==='DejaVu Sans');
