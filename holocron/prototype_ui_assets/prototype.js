/* THROWAWAY: design comparison only. All changes live in this tab, never in the MVP database. */
window.H={escape:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))};
const e=H.escape;
const names={D:'Holocron · D + E'};
const examples=[
{id:'sample-1',title:'Designing a smaller, calmer reading queue',publisher:'Sample source · design exercise',url:'',topic:'Personal knowledge',status:'ready',summary:'A useful reading queue makes the next decision obvious: read, save for later, or let it go. More collected links do not necessarily mean more useful knowledge.',detail:'This is illustrative content for comparing layouts, not an analysed external article. Try reviewing the proposed claims and looking at their evidence. This sample lets you judge information density alongside the real SQLite draft.',claims:[{text:'A reading queue should help you choose the next action.',evidence:'Illustrative evidence for this design exercise. This is not a retained publisher passage.'},{text:'Saved material needs a reason to return to it.',evidence:'Illustrative evidence only. No external analysis was performed.'}],tags:['Reading systems','Attention'],sample:true},
{id:'sample-2',title:'Understanding the trade-offs of local-first software',publisher:'Sample source · design exercise',url:'',topic:'Software architecture',status:'waiting',summary:'Captured for later. Its source has not been analysed.',detail:'Sample waiting item. Capture and analysis are separate steps.',claims:[],tags:['Local-first','Architecture'],sample:true},
{id:'sample-3',title:'A practical note on keeping evidence close',publisher:'Sample source · design exercise',url:'',topic:'Personal knowledge',status:'deferred',summary:'Keep the original source beside your interpretation so you can revisit the difference later.',detail:'Illustrative note for testing deferred-item presentation.',claims:[{text:'Source evidence and personal interpretation should remain distinguishable.',evidence:'Sample evidence text; not an external publisher claim.'}],tags:['Evidence','Writing'],sample:true}
];
const fallback={id:'1',title:'SQLite: a single database file',publisher:'SQLite · sample when no database supplied',url:'https://www.sqlite.org/onefile.html',topic:'SQLite Database File Format',status:'ready',summary:'SQLite keeps a database in a portable file in steady state. Transactions can also create temporary journal files.',detail:'This fallback is sample content. Start with --database to display the retained live SQLite analysis instead.',claims:[{text:'A database is a single file in steady state.',evidence:'Sample excerpt only; use the live database for actual retained passages.'}],tags:['Database design','Portability'],sample:true};
const seed=[...(window.PROTOTYPE_SNAPSHOT.length?window.PROTOTYPE_SNAPSHOT:[fallback]),...examples];
const initialPages=[{title:'Building a personal knowledge practice',topic:'Personal knowledge',summary:'A sample knowledge page for trying search and navigation. Capture the source, distinguish claims from your notes, and review before saving.',sample:true},{title:'Choosing local-first tools',topic:'Software architecture',summary:'Sample page: local ownership and portability are useful questions to ask when choosing tools.',sample:true}];
const route=new URLSearchParams(location.search);
let s={view:route.get('view')||'overview',topic:route.get('topic')||seed[0].topic,page:route.get('page')||'',statusFilter:'all',query:'',selected:route.get('item')||seed[0].id,allItems:structuredClone(seed),items:[],pages:structuredClone(initialPages),notice:'',variant:new URLSearchParams(location.search).get('variant')||'D',stateOpen:false};
if(!names[s.variant])s.variant='D';
let toastTimer;
function tell(message){s.notice=message;document.querySelector('#proto-toast').className='proto-toast';document.querySelector('#proto-toast').textContent=message;clearTimeout(toastTimer);toastTimer=setTimeout(()=>{document.querySelector('#proto-toast').className='';document.querySelector('#proto-toast').textContent='';},4200);}
function current(){return s.allItems.find(i=>i.id===s.selected)||s.allItems[0];}
function render(){
 syncRoute();
 const query=s.query.toLowerCase();s.items=s.allItems.filter(i=>[i.title,i.topic,i.summary,i.publisher,...i.tags].join(' ').toLowerCase().includes(query));
 document.body.dataset.variant=s.variant;
 document.title=`${names[s.variant]} · Holocron prototype`;
 s.topics=[...new Set([...s.allItems.map(i=>i.topic),...s.pages.map(p=>p.topic)])].map(name=>({name,items:s.items.filter(i=>i.topic===name),pages:s.pages.filter(p=>p.topic===name)}));
 document.querySelector('#app').innerHTML=window.HolocronShell(Object.assign({},s,{pages:s.pages.filter(p=>[p.title,p.topic,p.summary].join(' ').toLowerCase().includes(query))}));
 document.querySelector('#proto-switch').innerHTML=`<div class="proto-current"><small>DESIGN PREVIEW · D + E</small>Holocron</div><span class="hx-preview-note">Changes stay in this tab</span><button class="proto-state-button" data-action="state" aria-expanded="${s.stateOpen}">State / reset</button>`;
 const panel=document.querySelector('#proto-state');panel.hidden=!s.stateOpen;panel.innerHTML=`<b>Throwaway · in-memory only</b><p>Real trial snapshot + clearly labeled samples. Reload resets every action. No model calls or saved changes.</p><pre>${e(JSON.stringify({variant:s.variant,view:s.view,query:s.query,selected:s.selected,items:s.allItems.map(({id,status,sample})=>({id,status,sample})),pages:s.pages.map(({title,sample})=>({title,sample})),lastAction:s.notice},null,2))}</pre><button data-action="reset">Reset demo</button>`;
}
function switchVariant(key){s.variant=key;const u=new URL(location);u.searchParams.set('variant',key);history.replaceState(null,'',u);render();console.info('Holocron prototype state',JSON.stringify({variant:s.variant,view:s.view,query:s.query,selected:s.selected,items:s.allItems,pages:s.pages,lastAction:s.notice}));}
function cycle(n){}
function syncRoute(){const u=new URL(location);u.searchParams.set('variant','D');u.searchParams.set('view',s.view);u.searchParams.set('topic',s.topic);u.searchParams.set('item',s.selected);if(s.page)u.searchParams.set('page',s.page);else u.searchParams.delete('page');history.replaceState(null,'',u);}
function modal(title,body,footer=''){document.querySelector('#proto-modal').innerHTML=`<div class="proto-overlay"><section class="proto-dialog" role="dialog" aria-modal="true" aria-label="${e(title)}"><header><h2>${e(title)}</h2><button class="secondary" data-action="close" aria-label="Close dialog">×</button></header>${body}${footer?`<footer>${footer}</footer>`:''}</section></div>`;document.querySelector('.proto-dialog input,.proto-dialog textarea,.proto-dialog button')?.focus();}
function close(){document.querySelector('#proto-modal').innerHTML='';}
function capture(){modal('Keep something worth returning to',`<p>Save a link and what caught your attention.</p><form id="proto-capture"><label for="capture-url">Article URL</label><input id="capture-url" name="url" type="url" placeholder="https://…" required><label for="capture-note">Your private note</label><textarea id="capture-note" name="note" placeholder="Why does this matter to you?"></textarea><p><small>Prototype only. This link stays in this tab; no source is fetched or sent to a model.</small></p><footer><button type="button" class="secondary" data-action="close">Cancel</button><button type="submit">Save to inbox</button></footer></form>`);document.querySelector('#capture-url').focus();}
function action(name){
 const item=current();
 if(name==='close'){close();return;}
 if(name==='capture'){capture();return;}
 if(name==='state'){s.stateOpen=!s.stateOpen;render();return;}
 if(name==='reset'){s.allItems=structuredClone(seed);s.pages=structuredClone(initialPages);s.view='overview';s.query='';s.statusFilter='all';s.selected=seed[0].id;s.topic=seed[0].topic;close();tell('Demo reset. Your real knowledge is unchanged.');render();return;}
 if(name==='evidence'){modal('Read the source behind the draft',`<p><b>${e(item.title)}</b><br><small>${e(item.publisher)}${item.sample?' · SAMPLE':''}</small></p>${item.url?`<p><a href="${e(item.url)}" target="_blank" rel="noreferrer">Open original source ↗</a></p>`:''}<p class="proto-review-note">Citations show retained text, not a guarantee of correctness. Some SQLite anchors span sentence fragments; neighboring passages are included here.</p>${item.claims.length?item.claims.map((c,n)=>`<details ${n===0?'open':''}><summary>Claim ${n+1}: ${e(c.text)}</summary><blockquote>${e(c.evidence)}</blockquote></details>`).join(''):'<p>No analysis or passages yet. This item is waiting.</p>'}`);return;}
 if(name==='edit'){modal('Make the draft yours',`<p>Adjust the summary. Your note stays separate from source claims.</p><form id="proto-edit"><label for="edit-summary">Draft summary</label><textarea id="edit-summary" name="summary">${e(item.summary)}</textarea><label for="edit-topic">Topic</label><input id="edit-topic" name="topic" required value="${e(item.topic)}"><label for="edit-note">Your personal note</label><textarea id="edit-note" name="note">${e(item.note||'')}</textarea><small>Edits are kept in this tab. The claim citations stay attached to their original wording.</small><footer><button class="secondary" type="button" data-action="close">Cancel</button><button type="submit">Keep edits</button></footer></form>`);return;}
 if(name==='accept'){
  if(!item.claims.length){tell('This item needs analysis before it can become a knowledge page.');return;}
  modal('Add to your knowledge?',`<p><b>${e(item.topic)}</b></p><p>${e(item.summary)}</p><p class="proto-review-note">Review the source before trusting this draft. This prototype simulates saving to your library; your real database stays unchanged.</p>`,`<button class="secondary" data-action="close">Keep reviewing</button><button data-action="confirm-accept">Add to library</button>`);return;
 }
 if(name==='confirm-accept'){item.status='accepted';if(!s.pages.some(p=>p.sourceId===item.id))s.pages.unshift({title:item.topic,topic:item.topic,summary:item.summary,sample:item.sample,sourceId:item.id});close();tell('Added to the prototype library. Real knowledge unchanged.');render();return;}
 if(name==='defer'||name==='reject'){item.status=name==='defer'?'deferred':'rejected';tell(name==='defer'?'Set aside for later in this prototype.':'Draft dismissed in this prototype.');render();return;}
}
document.addEventListener('click',ev=>{
 const t=ev.target.closest('button,a,[data-item],[data-view],[data-action],[data-topic],[data-page],[data-filter]');if(!t)return;
 if(t.dataset.topic){ev.preventDefault();s.topic=t.dataset.topic;s.view='topic';s.query='';render();window.scrollTo(0,0);return;}
 if(t.dataset.page){ev.preventDefault();s.page=t.dataset.page;s.view='knowledge';render();window.scrollTo(0,0);return;}
 if(t.dataset.filter){s.statusFilter=t.dataset.filter;render();return;}
 if(t.dataset.cycle){cycle(Number(t.dataset.cycle));return;}
 if(t.dataset.variant){switchVariant(t.dataset.variant);return;}
 if(t.dataset.action){ev.preventDefault();action(t.dataset.action);return;}
 if(t.dataset.item){ev.preventDefault();s.selected=t.dataset.item;s.topic=current().topic;s.view='review';render();window.scrollTo(0,0);return;}
 if(t.dataset.view){ev.preventDefault();if(t.dataset.view==='capture'){capture();return;}s.view=t.dataset.view;s.query='';render();window.scrollTo(0,0);return;}
});
document.addEventListener('input',ev=>{if(!ev.target.matches('[data-search]'))return;const position=ev.target.selectionStart;s.query=ev.target.value;render();const input=document.querySelector('[data-search]');input?.focus();input?.setSelectionRange(position,position);});
document.addEventListener('submit',ev=>{
 if(ev.target.id==='proto-capture'){ev.preventDefault();const f=new FormData(ev.target);const url=String(f.get('url'));if(!['http:','https:'].includes(new URL(url).protocol)){tell('Use a public HTTP or HTTPS link.');return;}const host=new URL(url).hostname;s.allItems.unshift({id:'local-'+Date.now(),title:host+new URL(url).pathname.replaceAll('/',' / '),publisher:host,url,topic:'Unsorted',status:'waiting',summary:'Saved for analysis. No source was fetched in this prototype.',detail:'Your capture is queued in this tab only.',claims:[],tags:['Your capture'],sample:false,note:String(f.get('note'))});s.view='inbox';s.query='';close();tell('Link captured in this prototype. No model was called.');render();}
 if(ev.target.id==='proto-edit'){ev.preventDefault();const f=new FormData(ev.target);current().summary=String(f.get('summary'));current().note=String(f.get('note'));current().topic=String(f.get('topic')).trim()||'Unsorted';s.topic=current().topic;close();tell('Draft edited in this tab.');render();}
});
document.addEventListener('keydown',ev=>{if(ev.key==='Escape'){close();return;}if(ev.target.closest('input,textarea,select,[contenteditable]')||document.querySelector('.proto-overlay'))return;if(ev.key==='ArrowRight'){ev.preventDefault();cycle(1);}if(ev.key==='ArrowLeft'){ev.preventDefault();cycle(-1);}});
window.addEventListener('popstate',()=>{const r=new URLSearchParams(location.search);s.view=r.get('view')||'overview';s.topic=r.get('topic')||seed[0].topic;s.selected=r.get('item')||seed[0].id;s.page=r.get('page')||'';render();});
render();
