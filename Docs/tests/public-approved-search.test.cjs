const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const path=require("node:path");

const source=fs.readFileSync(path.join(__dirname,"../wanted/search-savefix-20261110.js"),"utf8");
const page=fs.readFileSync(path.join(__dirname,"../wanted/index.html"),"utf8");

test("public search JavaScript parses",()=>{
 assert.doesNotThrow(()=>new vm.Script(source));
});
test("public search uses approved provider printing IDs before historical fallback",()=>{
 assert.match(source,/cv_public_catalog_sets/);
 assert.match(source,/cv_public_catalog_search/);
 assert.match(source,/approvedCards\(query,field,chosenSet\)/);
 assert.match(source,/p_set_id:providerSetId/);
 assert.match(source,/if\(chosenSet\.startsWith\(PW_SET_PREFIX\)\)/);
 assert.match(source,/resolveDuplicateSearchCards\(approved\|\|\[\],validExternal,searchController.signal\)/);
 assert.match(source,/approvedImageUrl\(row\.image_path\)/);
 assert.match(source,/_cvArtworkApproved:!!image/);
 assert.match(source,/resolveDuplicateSearchCards\(approved,historical,searchController.signal,\{historicalOnly:true\}\)/);
 assert.match(source,/isApprovedCard\(card\)/);
});
test("verified PokéWallet cards remain selectable and can become wanted requests",()=>{
 assert.match(source,/source:card\._cvSource\|\|"pokewallet",card_id:card\._cvProviderId/);
 assert.match(source,/source: selectedCard\.source\|\|"tcgdex"/);
 assert.match(source,/approvedFinishKeys\(card\)/);
 assert.match(source,/populateFinishOptions\(finishKeys\)/);
 assert.match(source,/cv_wanted_requests/);
});
test("unverified artwork is excluded from the public card source",()=>{
 assert.doesNotMatch(source,/from\("cv_admin_image_reviews"\)/);
 assert.doesNotMatch(source,/from\("cv_admin_pokewallet_catalog"\)/);
 assert.doesNotMatch(source,/POKEWALLET_API_KEY/);
 assert.doesNotMatch(page,/id="wanted-build"|Search build:/);
 assert.match(page,/search-savefix-20261110\.js\?v=20261213-finish-copy/);
});

test("compact search presents pricing without presenting import diagnostics",()=>{
 assert.match(source,/marketLine\(card\)/);
 assert.match(source,/marketPrices:Array\.isArray\(row\.tcgplayer_prices\)/);
 assert.match(source,/appendTcgplayerMarket\(details,card\)/);
 assert.match(source,/View exact product on TCGplayer/);
 assert.match(source,/Price updated /);
 assert.match(source,/noopener noreferrer/);
 assert.match(source,/validatedTcgplayerUrl/);
 assert.doesNotMatch(page,/More card games are coming later/);
});

test("all imported card identities remain searchable without approved artwork",()=>{
 assert.match(source,/cv_public_catalog_search/);
 assert.match(source,/if\(card\._cvArtworkApproved&&card\.image\)/);
 assert.match(source,/return noArtwork\(\)/);
 assert.match(source,/externalArtForSet\(setId,searchController\.signal\)/);
 assert.match(source,/await Promise\.all\(\[catalogSetsReady,setNamesReady\]\)/);
});
test("artwork fallback refuses duplicate-number and special stamp mismatches",()=>{
 const start=source.indexOf("  function comparableSetName(");
 const end=source.indexOf("  async function search(query)",start);
 assert.ok(start>=0&&end>start);
 const setNames=new Map([["svp","Scarlet & Violet Black Star Promos"]]);
 const approvedSetNames=new Map([["pw:22872","SV: Scarlet & Violet Promo Cards"]]);
 const ctx={PW_SET_PREFIX:"pw:",setNames,approvedSetNames,
  setNamesReady:Promise.resolve(),
  setIdFor:c=>c.set?.id||String(c.id).split("-")[0],
  isPhysicalCard:()=>true,fetch:async()=>({ok:true,json:async()=>({cards:[]})})};
 vm.runInNewContext(source.slice(start,end)+
  "\nthis.testFallback=attachExactFallbackArtwork;this.isSpecial=isSpecialPrinting;",ctx);
 const pk=(id,name,num)=>({
   id:"pw:"+id,_cvProviderId:id,_cvApproved:true,_cvArtworkApproved:false,
   name,localId:num,set:{id:"pw:22872",name:"SV: Scarlet & Violet Promo Cards"},image:null
 });
 const external={id:"svp-27",name:"Pikachu",localId:"27",set:{id:"svp",name:"Scarlet & Violet Black Star Promos"},image:"https://example.test/pikachu"};
 const regular=pk("pk_regular","Pikachu","027");
 ctx.testFallback([regular],[external]);
 assert.equal(regular._cvArtworkCard,external);

 const duplicate=pk("pk_duplicate","Pikachu 027 Prerelease Staff","027");
 ctx.testFallback([regular,duplicate],[external]);
 assert.equal(duplicate._cvArtworkCard,undefined);
 const other=pk("pk_special","Pikachu Pokémon Center","028");
 const similar={...external,id:"svp-28",localId:"028",name:"Pikachu Pokémon Center"};
 ctx.testFallback([other],[similar]);
 assert.equal(other._cvArtworkCard,undefined);
 const wrong={...external,id:"sv1-27",set:{id:"sv1",name:"Scarlet & Violet Base Set"}};
 const plain=pk("pk_plain","Pikachu","027");
 ctx.testFallback([plain],[wrong]);
 assert.equal(plain._cvArtworkCard,undefined);
});

test("market reference stays inline and never claims verified NM pricing",()=>{
 assert.match(page,/id="inline-market-guide"/);
 assert.match(source,/function showInlinePricing\(card\)/);
 assert.match(source,/function tcgdexPriceRows\(details\)/);
 assert.match(source,/Not a verified NM-only price/);
 assert.match(source,/Use "\+marketUSD\.format\(price\)/);
 assert.match(source,/appendTcgplayerSearchLink\(text/);
});

function resolverFixtures(references={}){
 const start=source.indexOf("  function comparableSetName(");
 const end=source.indexOf("  async function attachPokewalletGapImages(",start);
 const finishes=source.slice(source.indexOf("  function approvedFinishKeys("),source.indexOf("  function approvedImageUrl("));
 const url=source.slice(source.indexOf("  function validatedTcgplayerUrl("),source.indexOf("  function marketUpdatedAt("));
 const setNames=new Map([["swsh7","Evolving Skies"],["swsh9tg","Brilliant Stars Trainer Gallery"],["base1","Base Set"],["sv8.5","Prismatic Evolutions"],["svp","Scarlet & Violet Black Star Promos"]]);
 const ctx={AbortController,setTimeout,clearTimeout,API:"https://api.example.test/cards",PW_SET_PREFIX:"pw:",setNames,
  setIdFor:c=>c.set?.id,
  fetch:async url=>{
    const ref=references[url.split("/").at(-1)];
    return {ok:!!ref,json:async()=>ref};
  }};
 vm.runInNewContext(url+finishes+source.slice(start,end)+
  ";this.dedupe=deduplicateIdenticalPrintings;this.resolve=resolveDuplicateSearchCards;",ctx);
 return ctx;
}
const run=(ctx,a,b,options)=>ctx.resolve(a,b,new AbortController().signal,options);
function canonical(id,name,number,product=246723,{id:setId="pw:2848",name:setName="SWSH07: Evolving Skies",variants=["Holofoil"],art=true}={}){
 return {id:"pw:"+id,_cvProviderId:id,_cvApproved:true,_cvArtworkApproved:art,name,localId:number,set:{id:setId,name:setName},tcgplayerUrl:product?"https://www.tcgplayer.com/product/"+product:null,variants};
}
function external(id,name,number,set="swsh7"){return {id,name,localId:number,set:{id:set}};}
function detail(e,product=246723,n=203,type="holo",extra={}){
 return {...e,...extra,set:{...e.set,cardCount:{official:n}},
  variants:extra.variants||{[type]:true},
  variants_detailed:extra.variants_detailed||[{type,size:"standard",thirdParty:{tcgplayer:product}}],
  pricing:{tcgplayer:{unit:"USD",updated:"2026-12-13",holofoil:{productId:product,marketPrice:100},
    normal:{productId:1,marketPrice:1}}}};
}
test("resolves separate Umbreon 214 and 215 printings, retains exact price and canonical IDs",async()=>{
 const e214=external("swsh7-214","Umbreon VMAX","214");
 const e215=external("swsh7-215","Umbreon VMAX","215");
 const a214={...canonical("pk214","Umbreon VMAX Secret","214/203",246722),rarity:"Secret Rare"};
 const a215=canonical("pk215","Umbreon VMAX Alternate Art Secret","215/203");
 const jp=canonical("pkJP","Umbreon VMAX","095/069",570557,{id:"pw:23637",name:"S6a: Eevee Heroes"});
 const rainbow=detail(e214,246722,203,"holo",{variants_detailed:[{type:"holo",size:"standard",foil:"rainbow",thirdParty:{tcgplayer:246722}}]});
 const ctx=resolverFixtures({[e214.id]:rainbow,[e215.id]:detail(e215)});
 const {cards}=await run(ctx,[a214,a215,jp],[e215,e214,e214]);
 assert.deepEqual(Array.from(cards,c=>c.id),["pw:pk214","pw:pk215","pw:pkJP"]);
 assert.equal(cards[1]._cvProviderId,"pk215");
 assert.equal(cards[1]._cvExactReference.pricing.tcgplayer.holofoil.marketPrice,100);
 assert.equal(cards[1]._cvExactReference.pricing.tcgplayer.normal,undefined);
 assert.equal(jp._cvExactReference,undefined);
});
test("does not collapse missing, conflicting, differently denominated or specialty prints",async()=>{
 const e=external("swsh7-215","Umbreon VMAX","215");
 const a=canonical("pk215","Umbreon VMAX Alternate Art Secret","215/203");
 const cases=[
  [a,null],[a,detail(e,900)],[a,detail(e,246723,220)],
  [a,detail(e,246723,203,"reverse")],
  [{...a,image:"https://images.cardvector.app/archive/cards/ja/s6a/card.webp"},detail(e)],
  [a,detail(e,246723,203,"holo",{image:"https://assets.tcgdex.net/ja/swsh/swsh7/215"})],
  [a,detail(e,246723,203,"holo",{variants:{holo:true,firstEdition:true}})],
  [a,detail(e,246723,203,"holo",{variants_detailed:[{type:"holo",stamp:"Staff",thirdParty:{tcgplayer:246723}}]})],
  [{...a,rarity:"Secret Rare"},detail(e,246723,203,"holo",{variants_detailed:[{type:"holo",foil:"master ball",thirdParty:{tcgplayer:246723}}]})],
  [canonical("staff","Umbreon VMAX Staff","215/203"),detail(e)],
  [canonical("ball","Umbreon VMAX Poké Ball Pattern","215/203"),detail(e)],
  [canonical("variant","Umbreon VMAX","215/203",246723,{variants:["Holofoil","Poké Ball"]}),detail(e)],
 ];
 for(const [candidate,d] of cases){
   const {cards}=await run(resolverFixtures({[e.id]:d}),[{...candidate}],[e]);
   assert.equal(cards.length,2);
 }
 const second=canonical("staff","Umbreon VMAX Staff","215/203",55);
 assert.equal((await run(resolverFixtures({[e.id]:detail(e)}),[a,second],[e])).cards.length,3);
});
test("legacy promos, old editions, prefixed numbers and no-art records preserve identity",async()=>{
 const tg=external("swsh9tg-TG23","Umbreon VMAX","TG23","swsh9tg");
 const old=external("base1-4","Charizard","4","base1");
 const promo=external("svp-27","Pikachu","27","svp");
 const recent=external("sv8.5-025","Eevee","025","sv8.5");
 const oldDetail=detail(old,42382,102,"holo",{variants:{holo:true,firstEdition:true}});
 const ctx=resolverFixtures({[tg.id]:detail(tg,264206,30),
  [old.id]:oldDetail,[promo.id]:detail(promo,30,101),[recent.id]:detail(recent,50,131,"normal")});
 const a=canonical("tg","Umbreon VMAX","TG023/TG30",264206,{id:"pw:3020",name:"Brilliant Stars Trainer Gallery",art:false});
 const b=canonical("base","Charizard","004/102",42382,{id:"pw:1",name:"Base Set"});
 const c=canonical("promo","Pikachu","027",30,{id:"pw:22872",name:"SV: Scarlet & Violet Promo Cards"});
 const d=canonical("recent","Eevee","025/131",50,{id:"pw:64",name:"Prismatic Evolutions",variants:["Normal"]});
 const {cards}=await run(ctx,[a,b,c,d],[tg,old,promo,recent]);
 assert.equal(cards.length,5);
 assert.ok(cards.includes(old));
 assert.equal(a._cvArtworkCard,tg);
 assert.equal((await run(ctx,[a,b],[tg,old],{historicalOnly:true})).cards.length,2);
 assert.deepEqual(Array.from((await run(ctx,[],[old,tg,old])).cards,c=>c.id),[old.id,tg.id]);
});
test("same-provider rows only collapse with matching number, product and finish identity",()=>{
 const ctx=resolverFixtures();
 const a=canonical("a","Klinklang Master Ball Pattern","063/086",1,{art:false});
 const b=canonical("b","Klinklang Master Ball Pattern","63/86",1);
 const poke=canonical("poke","Klinklang Poke Ball Pattern","63/86",1);
 const normal=canonical("normal","Klinklang","63/86",2,{variants:["Normal"]});
 const reverse=canonical("reverse","Klinklang","63/86",2,{variants:["Reverse Holofoil"]});
 const unknown=canonical("unknown","Klinklang","63/86",null);
 const unknown2=canonical("unknown2","Klinklang","63/86",null);
 assert.deepEqual(Array.from(ctx.dedupe([a,b,poke,normal,reverse,unknown,unknown2]),c=>c.id),
  ["pw:b","pw:poke","pw:normal","pw:reverse","pw:unknown","pw:unknown2"]);
});

test("set-filtered bulk wanted requests preserve every card's exact identity and finish",()=>{
 assert.match(page,/id="batch-panel"/);
 assert.match(page,/id="batch-items"/);
 assert.match(page,/id="batch-submit"/);
 assert.match(page,/id="batch-hint"/);
 assert.match(source,/function batchIsActive\(\)\{return Boolean\(setFilter\.value\);\}/);
 assert.match(source,/function batchSelectCard\(card,checked\)/);
 assert.match(source,/function submitBatch\(\)/);
 assert.match(source,/finishKeys\.includes\(finish\)/);
 assert.match(source,/source:isApprovedCard\(card\)\?card\._cvSource\|\|"pokewallet":"tcgdex"/);
 assert.match(source,/card_id:isApprovedCard\(card\)\?card\._cvProviderId:card\.id/);
 assert.match(source,/accepted_finishes:\[finish\]/);
 assert.match(source,/insert\(requests\.map\(request=>\(\{\.\.\.request,user_id:user\.id\}\)\)\)/);
 assert.match(source,/batchCards\.clear\(\)/);
 assert.match(source,/batchCards\.size>=99/);
});

test("viewport paging preserves total, order and batch checks without requesting offscreen artwork",()=>{
 const nodes=new Map();
 const mk=(type="div")=>({
  type,children:[],dataset:{},events:{},
  append(...list){for(const item of list){if(item?.type==="fragment")this.children.push(...item.children);else this.children.push(item);}},
  replaceChildren(){this.children=[];},
  setAttribute(key,value){this[key]=value;},
  addEventListener(key,value){this.events[key]=value;},
  focus(){this.focused=true;},
 });
 for(const id of ["results","result-count","more-results"])nodes.set(id,mk());
 const observed=[],hydrated=[];
 const context={
  document:{createElement:mk,createTextNode:text=>text,createDocumentFragment:()=>mk("fragment")},
  $:id=>nodes.get(id),results:nodes.get("results"),matches:[],visible:0,
  setNames:new Map([["pw:1","Test set"]]),setLabels:new Map(),
  setIdFor:c=>c.set.id,isApprovedCard:()=>true,approvedFinishKeys:()=>["holo"],finishNames:{holo:"Holo"},marketLine:()=>"",
  batchIsActive:()=>true,batchCards:new Map([["pw:card27",{}]]),batchKey:c=>c.id,
  tileObserver:{observe:tile=>observed.push(tile)},waitingTiles:new Map(),hydrateTiles:items=>hydrated.push(items),
  updateBatchVisibility:()=>{},clearTileObservers:()=>{},
 };
 const start=source.indexOf("  const RESULT_PAGE_SIZE=");
 const end=source.indexOf("  function comparableSetName(",start);
 vm.runInNewContext(source.slice(start,end)+";this.renderCards=render;",context);
 const cards=Array.from({length:31},(_,i)=>({id:"pw:card"+i,localId:String(i),name:"Card "+i,set:{id:"pw:1"}}));
 const grid=nodes.get("results"),more=nodes.get("more-results");
 context.renderCards(cards);
 assert.equal(grid.children.length,24);
 assert.equal(observed.length,24);
 assert.equal(hydrated.length,0);
 assert.equal(grid.children[0].children[0].children[0].type,"span");
 assert.equal(nodes.get("result-count").textContent,"31 matching cards");
 assert.equal(more.hidden,false);
 more.events.click();
 const titles=grid.children.map(row=>row.children[0].children[1].textContent);
 assert.deepEqual(titles,cards.map(c=>c.name));
 assert.equal(grid.children[24].children[0].focused,true);
 assert.equal(grid.children[27].children[1].children[0].checked,true);
 assert.equal(more.hidden,true);
 context.renderCards(cards);
 assert.equal(grid.children.length,31);
});

test("tile hydration batches only visible missing artwork lookups",async()=>{
 const start=source.indexOf("  const waitingTiles");
 const end=source.indexOf("  let activeVariantLoads",start);
 const fallbacks=[],variants=[],shown=[];
 const context={
  IntersectionObserver:class { constructor(callback){this.callback=callback;}observe(){}unobserve(){} },
  isApprovedCard:c=>c.approved,picture:c=>c.id,supabaseClient:{},
  attachPokewalletGapImages:async cards=>fallbacks.push(cards.map(c=>c.id)),
  enqueueVariant:c=>variants.push(c.id),setLabels:new Map()
 };
 vm.runInNewContext(source.slice(start,end)+";this.observer=tileObserver;this.tiles=waitingTiles;",context);
 const fixture=(id,info)=>{const button={};context.tiles.set(button,{button,card:{id,...info},art:{isConnected:true,replaceWith:s=>shown.push(s)}});return button;};
 const a=fixture("direct",{image:"https://example.test/a",approved:false});
 const b=fixture("gap",{approved:false});
 const c=fixture("offscreen",{approved:false});
 context.observer.callback([{target:a,isIntersecting:true},{target:b,isIntersecting:true},{target:c,isIntersecting:false}]);
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(variants,["direct","gap"]);
 assert.deepEqual(fallbacks.map(items=>Array.from(items)),[["gap"]]);
 assert.deepEqual(shown,["direct","gap"]);
 assert.equal(context.tiles.has(c),true);
});

test("deduplication still waits for an exact set name when the set registry is incomplete",()=>{
 assert.match(source,/missingSetName\?dates\.then\(identity\):identity\(\),dates/);
});

test("a verified Japanese printing uses its exact stable wanted ID and never renders a private scan",async()=>{
 const data=[
  {provider_id:"cc:japanese/aura-seeker/57/plain",set_id:"cc:japanese/aura-seeker",set_name:"Aura Seeker",
    card_name:"Mega Lucario Z ex",card_number:"057/078",variants:["holo"],image_path:"private-scan.avif"},
  {provider_id:"cc:japanese/aura-seeker/114/plain",set_id:"cc:japanese/aura-seeker",set_name:"Aura Seeker",
    card_name:"Mega Lucario Z ex",card_number:"114/078",variants:["non_holo"]},
  {provider_id:"cc:japanese/other/114/plain",set_id:"cc:japanese/aura-seeker",set_name:"Wrong set"}
 ];
 const opts=[];
 const ctx={PW_SET_PREFIX:"pw:",approvedSetNames:new Map(),setNames:new Map(),setFilter:{add:o=>opts.push(o)},Option:class {constructor(text,id){Object.assign(this,{text,id});}},validatedTcgplayerUrl:()=>null,
   supabaseClient:{rpc:async(name,args)=>name.endsWith("_sets")?{data:[data[0]]}:{data:data.filter(row=>row.set_id===args.p_set_id)}}};
 const start=source.indexOf("  function approvedFinishKeys(");
 const end=source.indexOf("  const catalogSetsReady=",start);
 vm.runInNewContext(source.slice(start,end)+";this.load=loadApprovedSets;this.cards=approvedCards;this.finishes=approvedFinishKeys",ctx);
 await ctx.load();
 assert.equal(opts[0].text,"Aura Seeker (Japanese)");
 const results=await ctx.cards("","name",opts[0].id);
 assert.deepEqual(Array.from(results,c=>c._cvProviderId),data.slice(0,2).map(row=>row.provider_id));
 assert.ok(results.every(c=>c._cvSource==="cardcorpus"&&!c.image&&!c._cvArtworkApproved));
 assert.deepEqual(Array.from(ctx.finishes(results[0])),["holo"]);
 assert.deepEqual(Array.from(ctx.finishes(results[1])),["normal"]);
});

test("finish copy omits unverified single finishes, but keeps distinct verified finishes",()=>{
 const resolver=fs.readFileSync(path.join(__dirname,"../card-finishes.js"),"utf8");
 const start=source.indexOf("  const finishNames =");
 const finishEnd=source.indexOf("  const pendingVariants",start);
 const labelStart=source.indexOf("  function variantLabel(");
 const labelEnd=source.indexOf("  function enqueueVariant(",labelStart);
 assert.ok(start>=0&&finishEnd>start&&labelStart>=0&&labelEnd>labelStart);
 const nodes=new Map();
 const make=()=>({textContent:"",hidden:false,disabled:false,items:[],
   replaceChildren(){this.items=[];this.value="";},
   append(...items){this.items.push(...items);},
   add(option){if(!this.items.length)this.value=option.value;this.items.push(option);},
   querySelectorAll(){return [];}});
 const $=id=>{if(!nodes.has(id))nodes.set(id,make());return nodes.get(id);};
 const ctx={window:{},$,document:{createElement:make,createTextNode:t=>t},Option:class{
   constructor(text,value){this.text=text;this.value=value;}
 }};
 vm.runInNewContext(resolver+source.slice(start,finishEnd)+source.slice(labelStart,labelEnd)+
   "\nthis.label=variantLabel;this.populate=populateFinishOptions;",ctx);
 const mcd={id:"mcd24-1",variants:{normal:true},variants_detailed:[{type:"normal",stamp:"McDonald’s"}]};
 const none={id:"missing-photo",image:null,variants:{}};
 const holo={id:"base1-4",variants:{holo:true}};
 const reverse={id:"sv8-19",variants:{reverse:true},image:null};
 const pair={id:"sv6-17",variants:{normal:true,reverse:true}};
 assert.equal(ctx.label(mcd),"");
 assert.equal(ctx.window.CardVectorCardFinishes.resolve(mcd).verified,false);
 assert.match(ctx.window.CardVectorCardFinishes.resolve(mcd).warning,/require verification/);
 assert.equal(ctx.label(none),"");
 assert.equal(ctx.label(holo),"Holo");
 assert.equal(ctx.label(reverse),"Reverse holo");
 assert.equal(ctx.label(pair),"Non-holo · Reverse holo");
 assert.equal(ctx.label({id:"sm9-39"}),"Holo · Reverse holo · Reviewed");
 ctx.populate(["normal"]);
 assert.equal($("preferred-finish").value,"normal");
 assert.equal($("finish-status").hidden,true);
 assert.equal($("finish-status").textContent,"");
 assert.equal($("accepted-finish-fieldset").hidden,true);
 ctx.populate(["holo","reverse"]);
 assert.equal($("preferred-finish").value,"");
 assert.equal($("preferred-finish").items.length,3);
 assert.equal($("finish-status").hidden,false);
 assert.equal($("accepted-finish-fieldset").hidden,false);
 ctx.populate([]);
 assert.equal($("preferred-finish").disabled,true);
 assert.equal($("accepted-finish-fieldset").hidden,true);
 assert.match($("finish-status").textContent,/cannot be saved/);
});
