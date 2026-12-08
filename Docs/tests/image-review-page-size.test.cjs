const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const page=fs.readFileSync(require('node:path').join(__dirname,'../image-review/index.html'),'utf8');
test('page size selector supports 30, 60 and 100, defaults to 60',()=>{
 const script=page.match(/<script>\s*([\s\S]*?)<\/script>/)?.[1];
 assert.ok(script);
 assert.doesNotThrow(()=>new vm.Script(script));
 assert.match(page,/id="page-size"/);
 for(const value of ['30','60','100'])assert.ok(page.includes('<option value="'+value+'"'));
 assert.match(page,/<option value="60" selected>/);
 assert.match(script,/let PAGE=60;/);
 assert.match(script,/PAGE=Number\(\$\("page-size"\)\.value\)\|\|60;page=0;refresh\(\)/);
 assert.match(script,/records=sorted\.slice\(page\*PAGE,\(page\+1\)\*PAGE\)/);
 assert.match(script,/page=0;\s*await refresh\(\)/);
});
