const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const page=fs.readFileSync(require('node:path').join(__dirname,'../image-review/index.html'),'utf8');
const script=page.match(/<script>\s*([\s\S]*?)<\/script>/)?.[1];
test('Image Review JS parses and successful bulk approvals load next pending batch',()=>{
 assert.ok(script);
 assert.doesNotThrow(()=>new vm.Script(script));
 const start=script.indexOf('async function approveBulkSelected()');
 const end=script.indexOf('async function loadArchive()',start);
 const code=script.slice(start,end);
 assert.ok(start>=0&&end>start);
 assert.match(code,/if\(approved&&\["uploaded","pending","missing","needs_review"\]\.includes\(\$\("filter"\)\.value\)\)/);
 assert.match(code,/page=0;\s*await refresh\(\);/);
 assert.match(code,/Next "\+records\.length\+" images loaded for review/);
 assert.match(code,/No more pending images in this set/);
});
test('Bulk workflow guards saves and confirms catalog sync',()=>{
 const start=script.indexOf('async function approveBulkSelected()');
 const end=script.indexOf('async function loadArchive()',start);
 const code=script.slice(start,end);
 assert.match(code,/if\(selected\.length!==bulkSelected\.size\)/);
 assert.match(code,/eq\("review_status","pending_review"\)/);
 assert.match(code,/eq\("candidate_path",path\)/);
 assert.match(code,/confirmed\?\.image_status!=="matched"/);
 assert.match(code,/failures\.push\(card\.card_name/);
});
