// Encode locally on an isolated page. Exercise real WebM decoding without
// packaging a binary fixture or relaxing the renderer's media policy.
const path=require("node:path");
const {writeFileSync}=require("node:fs");

module.exports=async function clipFixture(browser,name){
  const page=await browser.newPage({offline:true,serviceWorkers:"block"});
  const site="https://fixture.example.invalid";
  try{
    await page.route("**/*",route=>{
      const url=route.request().url();
      if(url===site+"/")return route.fulfill({contentType:"text/html",body:"<!doctype html>"});
      if(url===site+"/storyboard.js"||url===site+"/ui.js")
        return route.fulfill({path:path.join(__dirname,"../portal",new URL(url).pathname)});
      return route.abort();
    });
    await page.goto(site);
    const body=Buffer.from(await page.evaluate(async()=>{
      const {video}=await import("/storyboard.js");
      const frames=["Find the midpoint","Fold the paper"].map((step,i)=>({
        start_ms:i*1000,end_ms:(i+1)*1000,
        svg:'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720">'+
          '<rect width="1280" height="720" fill="#14397e"/>'+
          '<text x="640" y="140" text-anchor="middle" fill="white" font-family="sans-serif" font-size="74">'+step+'</text>'+
          '<rect x="360" y="230" width="'+(i?280:560)+'" height="360" fill="#edf2fb"/>'+
          '<path d="M640 230v360" stroke="#32ab99" stroke-width="12" stroke-dasharray="20 10"/></svg>'
      }));
      const data=await video({frames,duration_ms:2000},()=>true,()=>{});
      return [...new Uint8Array(await data.arrayBuffer())];
    }));
    if(process.env.STUDIO_TEST_SHOTS)writeFileSync(path.join(process.env.STUDIO_TEST_SHOTS,name+".webm"),body);
    return body;
  }finally{await page.close();}
};
