// Original silent synthetic VP8 clip, generated offline from two solid
// geometric scenes. The Stage test still exercises real browser decoding.
const path=require("node:path");
const {readFileSync,writeFileSync}=require("node:fs");

module.exports=async function clipFixture(name){
  const body=readFileSync(path.join(__dirname,"support/stage-synthetic-vp8.webm"));
  if(process.env.STUDIO_TEST_SHOTS)writeFileSync(path.join(process.env.STUDIO_TEST_SHOTS,name+".webm"),body);
  return body;
};
