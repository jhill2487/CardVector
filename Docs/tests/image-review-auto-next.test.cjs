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
 const end=script.indexOf('function loadArchive()',start);
 const code=script.slice(start,end);
 assert.ok(start>=0&&end>start);
 assert.match(code,/if\(approved&&\["uploaded","pending","missing","needs_review"\]\.includes\(\$\("filter"\)\.value\)\)/);
 assert.match(code,/page=0;\s*await refresh\(\);/);
 assert.match(code,/Next "\+records\.length\+" images loaded for review/);
 assert.match(code,/No more pending images in this set/);
});
test('Bulk workflow guards saves and confirms catalog sync',()=>{
 const start=script.indexOf('async function approveBulkSelected()');
 const end=script.indexOf('function loadArchive()',start);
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
 const nodes={set:node(),filter:{value:"uploaded"},"set-progress":node(),"all-sets":node(),"all-sets-scope":node()};
 const vivid={set_id:"2701",set_name:"Vivid Voltage",imported_cards:203,matched_cards:159,staged_count:1};
 const evolving={set_id:"2848",set_name:"Evolving Skies",imported_cards:237,matched_cards:162,staged_count:0};
 const ctx={crossSet:false,sets:[vivid,evolving],$:id=>nodes[id],document:{createElement:node},element:(tag,cls,txt)=>Object.assign(node(),{textContent:txt})};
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
 vivid.deferred_count=1;
 ctx.draw("2701");
 assert.deepEqual(nodes.set.options.map(x=>x.textContent),["No sets with ready images"]);
 assert.equal(nodes["all-sets-scope"].hidden,true);
 nodes.filter.value="deferred";
 ctx.draw("2848");
 assert.deepEqual(nodes.set.options.map(x=>x.textContent),["Vivid Voltage (0 ready · 1 later · 43 left)"]);
 nodes.filter.value="all";
 ctx.draw("2848");
 assert.equal(nodes["all-sets-scope"].hidden,false);
 assert.equal(nodes.set.value,"2848");
 assert.deepEqual(counts(),[["162","Matched"],["0","Ready to review"],["75","No image staged"]]);
});

test('one catalog query loads each numbered page with exact review identities',async()=>{
 const from=script.indexOf('function reviewForCard('),to=script.indexOf('async function authorized()',from);
 const nodes=Object.fromEntries(['set','filter','cards','counts','set-note','previous','next'].map(k=>[k,{value:'',replaceChildren(){}}]));
 nodes.set.value='2807';nodes.filter.value='uploaded';
 const rows=Array.from({length:235},(_,i)=>({provider_id:'id'+i,card_number:String(235-i)+'/198',
  image_status:i<2?'matched':'pending',cv_admin_image_reviews:{review_status:'pending_review',candidate_path:'r2/'+i+'.jpg'}}));
 let calls=0;
 const q={select(v){assert.match(v,/cv_admin_image_reviews\(review_status,candidate_path,notes,verification_note\)/);return this;},
  eq(){return this;},order(){return this;},range(){return Promise.resolve({data:rows,error:null});}};
 const ctx={crossSet:false,refreshEpoch:0,records:[],hasMore:false,decisions:new Map(),bulkSelected:new Set(),page:0,PAGE:60,
  $:id=>nodes[id],numericCardOrder:(a,b)=>parseInt(a.card_number)-parseInt(b.card_number),
  stagedReview:r=>r?.review_status==='pending_review'&&!!r.candidate_path,
  renderSetProgress(){},renderSetOptions(){},updateBulkControls(){},render(){},
  db:{from(table){calls++;assert.equal(table,'cv_admin_pokewallet_catalog');return q;}}};
 vm.runInNewContext(script.slice(from,to)+'this.refresh=refresh;',ctx);
 await ctx.refresh();
 assert.equal(calls,1);
 assert.equal(ctx.records.length,60);
 assert.equal(ctx.records[0].card_number,'1/198');
 assert.equal(ctx.decisions.get('id234').candidate_path,'r2/234.jpg');
 ctx.page=1;
 await ctx.refresh();
 assert.equal(calls,2);
 assert.equal(ctx.records[0].card_number,'61/198');
 nodes.filter.value='unstaged';
 await ctx.refresh();
 assert.equal(ctx.records.length,0);
});

test('the base view defers advanced candidate searches and duplicate preview loads',()=>{
 const boot=script.slice(script.indexOf('async function authorized()'),script.indexOf('async function init()'));
 const detail=script.slice(script.indexOf('function detail('),script.indexOf('function render()'));
 assert.doesNotMatch(boot,/loadArchive\(/);
 assert.match(detail,/advanced\.addEventListener\("toggle"[\s\S]*loadArchive\(\)/);
 assert.match(detail,/if\(savedImage&&!uploadedCandidate\)/);
 assert.match(script,/rememberApprovedCard\(path,card\)/);
});

test('Review later moves an exact staged candidate both ways without replacing notes or its path',async()=>{
 const a=script.indexOf('const VERIFY_NOTE_MAX='),b=script.indexOf('function detail(',a);
 const fixture={provider_id:'card-a',review_status:'pending_review',candidate_path:'set/0001.jpg',notes:'preserve'};
 const card={provider_id:'card-a',image_status:'pending',image_path:null};
 let filters,updates,stale=false;
 const db={auth:{getUser:async()=>({data:{user:{id:'admin'}}})},from(table){
  assert.equal(table,'cv_admin_image_reviews');
  return {update(payload){updates=payload;filters={};return this;},
   eq(key,value){filters[key]=value;return this;},
   select(){return Promise.resolve({data:stale?[]:[{...fixture,review_status:updates.review_status??filters.review_status,verification_note:updates.verification_note??null}]});}};
 }};
 const ctx={db};
 vm.runInNewContext(script.slice(a,b)+'this.move=moveReviewCandidate;',ctx);
 const deferred=await ctx.move(card,fixture,'deferred');
 assert.equal(deferred.review_status,'deferred');
 assert.deepEqual(filters,{provider_id:'card-a',review_status:'pending_review',candidate_path:'set/0001.jpg'});
 assert.deepEqual(Object.keys(updates).sort(),['review_status','reviewed_at','reviewed_by']);
 assert.equal(deferred.notes,'preserve');
 const queued=await ctx.move(card,deferred,'pending_review');
 assert.equal(queued.review_status,'pending_review');
 assert.equal(filters.review_status,'deferred');
 const noted=await ctx.move(card,deferred,null,' Check the STAFF stamp. ');
 assert.equal(noted.review_status,'deferred');
 assert.deepEqual(Object.keys(updates).sort(),['reviewed_at','reviewed_by','verification_note']);
 assert.equal(noted.verification_note,'Check the STAFF stamp.');
 assert.equal((await ctx.move(card,fixture,'deferred','  ')).verification_note,null);
 await assert.rejects(ctx.move(card,fixture,'deferred','x'.repeat(501)),/500 characters/);
 stale=true;
 await assert.rejects(ctx.move(card,fixture,'deferred'),/changed before/);
 await assert.rejects(ctx.move({...card,image_path:'approved.jpg'},fixture,'deferred'),/expected queue/);
});

test('a deferred image is not counted as ready or unstaged',()=>{
 const a=script.indexOf('function stagedReview('),b=script.indexOf('async function reloadReviewSets()',a);
 const set={imported_cards:4,matched_cards:1,staged_count:2,deferred_count:1};
 const ctx={};
 vm.runInNewContext(script.slice(a,b)+'this.progress=setProgress;this.ready=stagedReview;',ctx);
 assert.equal(ctx.ready({review_status:'deferred',candidate_path:'a.jpg'}),false);
 assert.deepEqual({...ctx.progress(set)},{total:4,matched:1,remaining:3,ready:2,deferred:1,unstaged:0});
});

test('cross-set queue filters unsafe and deferred candidates and offers finishable sets first',async()=>{
 const from=script.indexOf('function rankCrossSetCards('),to=script.indexOf('function showReviewScope()',from);
 const sets=[
  {set_id:'10',set_name:'A First Alphabetically',imported_cards:4,matched_cards:0},
  {set_id:'20',set_name:'Z Finish This',imported_cards:2,matched_cards:0}
 ];
 const row=(provider_id,set_id,number,review_status='pending_review',candidate_path='test/card.jpg',image_status='pending')=>({
  provider_id,review_status,candidate_path,notes:'fixture',
  cv_admin_pokewallet_catalog:{provider_id,set_id,card_number:String(number),image_status}
 });
 const rows=[row('a', '10', 1),row('b','20',10),row('c','20',2),row('d','20',7,'deferred'),
  row('e','30',1),row('f','10',6,'pending_review',null),row('g','10',2,'pending_review','test/card.jpg','matched')];
 const filters={};
 const q={select(s){assert.match(s,/cv_admin_pokewallet_catalog!inner/);return this;},
  eq(k,v){filters[k]=v;return this;},not(){return this;},neq(){return this;},is(){return this;},order(){return this;},
  range(a,b){assert.deepEqual([a,b],[0,999]);return Promise.resolve({data:rows});}};
 const ctx={sets,refreshEpoch:1,db:{from(t){assert.equal(t,'cv_admin_image_reviews');return q;}},
  numericCardOrder:(a,b)=>Number(a.card_number)-Number(b.card_number),
  eligibleStagedCard:(c,r)=>c.image_status!=='matched'&&r.review_status==='pending_review'&&Boolean(r.candidate_path)};
 vm.runInNewContext(script.slice(from,to)+'this.load=loadCrossSetCards;',ctx);
 const result=await ctx.load(1);
 assert.equal(filters.review_status,'pending_review');
 assert.equal(Array.from(result,x=>x.provider_id).join(','),'c,b,a');
 assert.equal(result[0].cv_admin_image_reviews.notes,'fixture');
 ctx.refreshEpoch=2;
 assert.equal((await ctx.load(1)).length,0);
});
