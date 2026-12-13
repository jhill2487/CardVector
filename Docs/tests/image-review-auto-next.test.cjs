const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const page=fs.readFileSync(require('node:path').join(__dirname,'../image-review/index.html'),'utf8');
const script=page.match(/<script>\s*([\s\S]*?)<\/script>/)?.[1];
test('Image Review JS parses and completed server batches repopulate the live queue',async()=>{
 assert.ok(script);
 assert.doesNotThrow(()=>new vm.Script(script));
 const start=script.indexOf('function bulkStorageKey()');
 const end=script.indexOf('function loadArchive()',start);
 const code=script.slice(start,end);
 assert.ok(start>=0&&end>start);
 const receipts=new Map();
 const card={provider_id:'exact-print',set_id:'set-a'};
 const path='set/0001.jpg';
 const storage=new Map();
 let saved=0;
 const payloads=[];
 const db={rpc:async(name,input)=>{
  payloads.push({name,input});
  if(name==='cv_submit_bulk_image_approval'){
   assert.equal(input.p_items.length,1);
   assert.equal(input.p_items[0].provider_id,card.provider_id);
   assert.equal(input.p_items[0].candidate_path,path);
   if(!receipts.has(input.p_request_id))receipts.set(input.p_request_id,{request_id:input.p_request_id,status:'queued',total:1});
   return {data:receipts.get(input.p_request_id)};
  }
  assert.equal(name,'cv_bulk_image_approval_status');
  return {data:receipts.get(input.p_request_id)??null};
 }};
 const makeBrowser=()=>{
  const output={textContent:''},browser={db,bulkJobId:null,bulkJobTimer:null,bulkStatusInFlight:false,bulkUserId:'admin',bulkBusy:false,bulkJobStorageFailed:false,bulkPendingItems:null,
   bulkSelected:new Set([card.provider_id]),crossSet:false,decisions:new Map([[card.provider_id,{candidate_path:path}]]),
   readyBulkEntries:()=>[card],window:{confirm:()=>true},crypto:{randomUUID:()=>'request-a'},updateBulkControls(){},
   reloadReviewSets(){saved++;},setTimeout(){return 1;},clearTimeout(){},$:()=>output,
   localStorage:{setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k),removeItem:k=>storage.delete(k)}};
  vm.runInNewContext(code+"this.submit=approveBulkSelected;this.restore=restoreBulkJob",browser);
  return {browser,output};
 };
 const first=makeBrowser();
 await first.browser.submit();
 assert.match(first.output.textContent,/You can leave this page/);
 assert.deepEqual(JSON.parse(storage.get('cardvector.image-review.bulk.admin')),{request_id:'request-a'});
 assert.equal(payloads.length,1);
 // A completed server job can be recovered by an entirely new browser tab.
 receipts.set('request-a',{request_id:'request-a',status:'completed',total:1,approved:1,skipped:0,failed:0});
 const second=makeBrowser();
 await second.browser.restore();
 assert.match(second.output.textContent,/1 of 1 images approved/);
 assert.equal(payloads.length,2);
 assert.equal(payloads[1].input.p_request_id,'request-a');
 assert.equal(saved,1);
 assert.equal(storage.size,0);
});

test('queue overview shows finishable work and blockers before a set is opened',()=>{
 const start=script.indexOf('function stagedReview(');
 const end=script.indexOf('async function reloadReviewSets()',start);
 const actionsStart=script.indexOf('function switchQueue('),actionsEnd=script.indexOf('async function refresh()',actionsStart);
 const nodes={};
 const node=()=>({
  children:[], value:"", textContent:"", checked:false,dataset:{},
  setAttribute(k,v){this[k]=v;},
  get options(){return this.children;},
  append(...items){for(const item of items){if(!this.children.length&&!this.value)this.value=item.value;this.children.push(item);}},
  replaceChildren(){this.children=[];this.value="";}
 });
 const $=id=>nodes[id]??(nodes[id]=node());
 const vivid={set_id:"2701",set_name:"Vivid Voltage",imported_cards:203,matched_cards:159,staged_count:1,deferred_count:2};
 const evolving={set_id:"2848",set_name:"Evolving Skies",imported_cards:237,matched_cards:235,staged_count:2};
 const missing={set_id:"2888",set_name:"Missing only",imported_cards:10,matched_cards:9,staged_count:0};
 $("filter").value="uploaded";
 const ctx={crossSet:false,sets:[vivid,evolving,missing],setCoverageLoaded:true,bulkBusy:false,page:0,previousSetFilter:"uploaded",
  $,document:{createElement:node,querySelectorAll:()=>[]},element:(tag,cls,txt)=>Object.assign(node(),{textContent:txt}),
  configureFolder(){},updateBulkControls(){},refresh(){}};
 vm.runInNewContext(script.slice(start,end)+script.slice(actionsStart,actionsEnd)+"this.draw=renderSetOptions;this.change=switchQueue;",ctx);
 ctx.draw();
 assert.deepEqual($("set").options.map(o=>o.value),["2848","2701"]);
 assert.match($("queue-next").textContent,/Evolving Skies can be finished now: 2 ready/);
 assert.match($("queue-blocker").textContent,/Missing only: 1 card needs an exact image/);
 assert.equal($("queue-ready").textContent,"3");
 assert.equal($("queue-deferred").textContent,"2");
 const {setId,queueTarget}=$("queue-open-next").dataset;
 ctx.change(queueTarget,setId); // direct CTA is the first and only tap
 assert.equal($("set").value,"2848");
 ctx.change("unstaged","2888"); // queue tile, then choose this set
 assert.equal($("set").value,"2888");
 assert.match($("queue-blocker").textContent,/Missing only: 1 card needs an exact image/);
 assert.equal($("set-progress").children[1].children[2].children[0].textContent,"1");
 ctx.change("deferred","2701");
 assert.deepEqual($("set").options.map(o=>o.value),["2701"]);
 assert.equal($("all-sets-scope").hidden,true);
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
 const ctx={queueCounts:{uploaded:"ready",unstaged:"unstaged"},crossSet:false,refreshEpoch:0,records:[],hasMore:false,decisions:new Map(),bulkSelected:new Set(),page:0,PAGE:60,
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
