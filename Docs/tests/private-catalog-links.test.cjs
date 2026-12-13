const {test}=require("node:test");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const vm=require("node:vm");
const html=readFileSync(join(__dirname,"../catalog-search-test/index.html"),"utf8");
const source=html.match(/<script>\(\(\)=>\{[\s\S]*?<\/script>/)[0].slice(8,-9);
const wanted=readFileSync(join(__dirname,"../wanted/search-savefix-20261110.js"),"utf8");
test("admin catalog preview compiles and private links never enter public Find Cards",()=>{
 assert.doesNotThrow(()=>new vm.Script(source));
 assert.match(source,/db\.from\('cv_admin_catalog_preview'\)/);
 assert.match(source,/row\.source==='cardcorpus'&&row\.image_status==='private_linked'/);
 assert.match(source,/link\.rel='noopener noreferrer'/);
 assert.doesNotMatch(wanted,/cv_admin_catalog_preview|private_r2_key/);
});
test("private scans use only the expected signed-in R2 destination",()=>{
 const code=source.slice(source.indexOf("function privateImageLink("),source.indexOf("const literal="));
 const ctx=vm.createContext({encodeURIComponent});
 vm.runInContext(code,ctx);
 const link=ctx.privateImageLink("cards/ja/m7/001-non-holo.avif");
 assert.equal(new URL(link).host,"dash.cloudflare.com");
 assert.match(link,/buckets\/cardvector-jp-images\/objects\/cards%2Fja%2Fm7%2F001-non-holo\.avif/);
 assert.equal(new URL(link).searchParams.get('prefix'),"cards/ja/m7/");
 for(const malformed of ["https://example.com/file.avif","cards/ja/../001-non-holo.avif",
   "cards/en/m7/001-non-holo.avif","cards/ja/m7/test.avif?d=1",null])assert.equal(ctx.privateImageLink(malformed),null);
});
