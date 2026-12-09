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

test('set menu distinguishes matched, ready and unstaged, and updates after approval',()=>{
 const start=script.indexOf('function stagedReview(');
 const end=script.indexOf('async function reloadReviewSets()',start);
 const node=()=>({
  children:[], value:"", textContent:"", checked:false,
  get options(){return this.children;},
  append(...items){for(const item of items){if(!this.children.length&&!this.value)this.value=item.value;this.children.push(item);}},
  replaceChildren(){this.children=[];this.value="";}
 });
 const nodes={set:node(),"set-progress":node(),"all-sets":node()};
 const vivid={set_id:"2701",set_name:"Vivid Voltage",imported_cards:203,matched_cards:159,staged_count:1};
 const evolving={set_id:"2848",set_name:"Evolving Skies",imported_cards:237,matched_cards:162,staged_count:0};
 const ctx={sets:[vivid,evolving],$:id=>nodes[id],document:{createElement:node},element:(tag,cls,txt)=>Object.assign(node(),{textContent:txt})};
 vm.runInNewContext(script.slice(start,end)+"this.draw=renderSetOptions;this.update=updateSetProgress",ctx);
 const counts=()=>nodes["set-progress"].children[1].children.map(tile=>tile.children.map(x=>x.textContent));
 ctx.draw();
 assert.deepEqual(nodes.set.options.map(x=>x.textContent),["Vivid Voltage (1 ready · 44 left)"]);
 assert.deepEqual(counts(),[["159","Matched"],["1","Ready to review"],["43","No image staged"]]);
 const pending={review_status:"pending_review",candidate_path:"example.jpg"};
 ctx.update({set_id:"2701",image_status:"needs_review"},pending,{...pending,review_status:"approved"},true);
 assert.equal(nodes.set.options[0].textContent,"Vivid Voltage (0 ready · 43 left)");
 assert.deepEqual(counts(),[["160","Matched"],["0","Ready to review"],["43","No image staged"]]);
 nodes["all-sets"].checked=true;
 ctx.draw("2848");
 assert.equal(nodes.set.value,"2848");
 assert.deepEqual(counts(),[["162","Matched"],["0","Ready to review"],["75","No image staged"]]);
});
