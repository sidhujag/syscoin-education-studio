// Exact display identities only; repeated rows retain their original names and IDs.
const assert=require("node:assert/strict"),{test}=require("node:test");
test("Equivalent labels only collide across distinct destinations",async()=>{
 const {channelDisambiguators,channelTitle,identitySuffixes}=await import("../portal/ui.js");
 const rows=(...pairs)=>pairs.map(([id,title])=>({id,title}));
 const repeat=rows(["7","Review"],["7","Review"],["7","Release"]);
 assert.deepEqual([...channelDisambiguators(repeat)],[]);
 const different=rows(["7","Review"],["7","Review"],["25","Review"],["7","Release"],["30","Release"]);
 const marks=channelDisambiguators(different);
 for(const {id,title} of different)assert.equal(channelTitle(title,id,"",marks.get(id)),title+" · Channel #"+id);
 assert.equal(marks.size,3);
 const blank=rows(["7",""],["7",""],["25",""]);
 assert.deepEqual([...channelDisambiguators(blank)], [["7","Channel #7"],["25","Channel #25"]]);
 const members=[{id:"a",title:"Same"},{id:"a",title:"Same"},{id:"b",title:"Same"}];
 assert.deepEqual([...identitySuffixes(members,m=>m.title,m=>m.id)], [["a","a"],["b","b"]]);
 assert.deepEqual([...channelDisambiguators(rows(["7","Review"],["25","Release"]))],[]);
});
