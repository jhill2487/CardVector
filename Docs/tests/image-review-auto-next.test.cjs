const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const page=fs.readFileSync(require('node:path').join(__dirname,'../image-review/index.html'),'utf8');
test('Image Review JS parses and full review page loads next batch automatically',()=>{
 const m=[...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].pop();
 assert.ok(m,'inline Image Review script');
 assert.doesNotThrow(()=>new vm.Script(m[1]));
 assert.match(page,/const pageCardCount=records\.length;/);
 assert.match(page,/approved===selected\.length&&selected\.length===pageCardCount&&failures\.length===0/);
 assert.match(page,/if\(completedEntirePage&&\$\("filter"\)\.value==="uploaded"\)/);
 assert.match(page,/page=0;\s*await refresh\(\);/);
 assert.match(page,/Next "\+records\.length\+" images loaded for review/);
 assert.match(page,/No more staged images remain in this set/);
});
test('Failures do not trigger automatic batch advancement',()=>{
 const start=page.indexOf('async function approveBulkSelected()');
 const end=page.indexOf('async function loadArchive()',start);
 const code=page.slice(start,end);
 assert.ok(start>=0&&end>start);
 assert.match(code,/failures\.length===0/);
 assert.match(code,/if\(selected\.length!==bulkSelected\.size\)/);
 assert.match(code,/eq\("review_status","pending_review"\)/);
 assert.match(code,/eq\("candidate_path",path\)/);
});
