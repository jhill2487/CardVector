const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const page=fs.readFileSync(path.join(__dirname,'../status/index.html'),'utf8');
const script=[...page.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)].map(m=>m[1]).filter(Boolean).at(-1);
test('developer dashboard script parses and all queried elements exist',()=>{
 assert.ok(script);
 assert.doesNotThrow(()=>new vm.Script(script));
 const ids=[...page.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1]);
 assert.equal(new Set(ids).size,ids.length,'duplicate HTML ids');
 const references=[...script.matchAll(/\$\("([^"]+)"\)/g)].map(m=>m[1]);
 for(const id of references)assert.ok(ids.includes(id),'missing element: '+id);
});
test('pipeline snapshot is live, administrator-only, and distinguishes last usage from current quota',()=>{
 assert.match(script,/client\.rpc\("cv_admin_dashboard_pipeline_snapshot"\)/);
 assert.match(script,/getPipeline\(\),getImageImporterActivity\(\)/);
 assert.match(script,/data\.latest_quota_record/);
 assert.match(script,/when!==today\?" No quota entry recorded for today\."/);
 assert.match(script,/getImageImporterActivity\(\)/);
 assert.match(page,/Last recorded UTC day/);
 assert.match(page,/id="pipeline-queue"/);
 assert.match(page,/id="pipeline-progress"/);
});
test('old checkpoint explicitly marked historical and legacy set coverage is limited',()=>{
 assert.match(page,/Metadata importer checkpoint \(historical\)/);
 assert.match(page,/Historical checkpoint/);
 assert.match(script,/ordered\.slice\(0,12\)/);
 assert.match(page,/Legacy R2 folder coverage by set/);
});
