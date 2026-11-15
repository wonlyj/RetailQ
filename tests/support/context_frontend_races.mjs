import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import vm from 'node:vm';
const scenario=process.argv[2];
class Element {
 constructor(){this.children=[];this.handlers={};this.value='';this.style={};this.dataset={};this.textContent='';this.hidden=false;this.classList={add(){},remove(){},contains:()=>false,toggle(){}};}
 append(...x){this.children.push(...x);} replaceChildren(...x){this.children=x;} addEventListener(n,f){this.handlers[n]=f;}
 setAttribute(){} contains(){return false;} focus(){} scrollTo(){} get firstChild(){return this.children[0]||new Element();}
 querySelector(){return new Element();} querySelectorAll(){return [];} showModal(){} close(){}
 async click(){if(!this.disabled)return this.handlers.click?.({preventDefault(){}});}
}
const elements=new Map(),el=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const storage=new Map();let count=0;const issued=[];
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const slow=deferred();
const raw=(id,content='原文😀\n下一行')=>({id:String(id),role:id%2?'user':'assistant',content,created_at:'2026-11-15',turn_id:null,status:'complete',citations:[],actions:[]});
const server=Array.from({length:25},(_,n)=>({id:String(25-n),preview:`首问${25-n}`,has_summary:n===0,created_at:'2026-11-15',status:'进行中'}));
const response=data=>({ok:true,json:async()=>data});
const fetch=async(path,options)=>{
 issued.push({path,options});
 if(path==='/health')return response({});
 if(path==='/api/chat/stream')return {ok:false,status:503,json:async()=>({error:{message:'controlled stop'}})};
 if(path.startsWith('/api/conversations?')){if(scenario==='failure')throw Error('offline');return response({conversations:server});}
 if(path.includes('/pending?'))return response({pending:null});
 if(path.includes('/messages?')){
  if(scenario==='failure')throw Error('offline');
  if(['race','history-controls'].includes(scenario)&&path.includes('/1/'))return slow.promise;
  return response({conversation_id:path.split('/')[3],messages:Array.from({length:240},(_,i)=>raw(i+1,path.includes('/2/')?'B':'A'))});
 }
 throw Error('unexpected '+path);
};
const context=vm.createContext({console,URLSearchParams,AbortController,TextDecoder,fetch,crypto:{randomUUID:()=>`local-${++count}`},
 setTimeout:()=>1,clearTimeout(){},localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
 sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},navigator:{},
 window:{matchMedia:()=>({matches:false,addEventListener(){}})},
 document:{getElementById:el,createElement:()=>new Element(),createDocumentFragment:()=>new Element(),createElementNS:()=>new Element(),createTextNode:t=>t,querySelector:()=>new Element(),querySelectorAll:()=>[],addEventListener(){}}});
const modules=new Map();
async function load(name){
 if(modules.has(name))return modules.get(name);
 let source=await fs.readFile(new URL('../../retailq/web/'+name,import.meta.url),'utf8');
 if(name==='app.js')source+='\nexport { selectSession,refreshConversations,newSession,current,send,sessions,resumeOrder };\nexport function setBusy(x){busy=x;}';
 const m=new vm.SourceTextModule(source,{context});modules.set(name,m);
 await m.link(s=>load(s.replace('./','')));return m;
}
const app=await load('app.js');await app.evaluate();const api=app.namespace;
await api.refreshConversations();
if(scenario==='full'){
 assert.equal(api.sessions.filter(x=>x.conversationId).length,25);
 const s=api.sessions.find(x=>x.conversationId===25);assert.equal(s.hasSummary,true);assert.equal(s.title,'首问25');
 await api.selectSession(s);assert.equal(api.current().messages.length,240);assert.equal(api.current().messages[0].text,'A');
}else if(scenario==='race'){
 const a=api.sessions.find(x=>x.conversationId===1),b=api.sessions.find(x=>x.conversationId===2);
 const old=api.selectSession(a);await api.selectSession(b);slow.resolve(response({conversation_id:'1',messages:[raw(1,'lateA')]}));await old;
 assert.equal(api.current().conversationId,2);assert.equal(api.current().messages[0].text,'B');assert.equal(b.messages.length,240);
}else if(scenario==='failure'){
 assert.equal(el('toast').textContent,'');
 const old={id:'old',conversationId:1,title:'old',messages:[{id:'c',turnId:'t',role:'user',text:'cached'}]};api.sessions.push(old);
 await api.selectSession(old);assert.equal(api.current().messages[0].text,'cached');assert.equal(old.historyError,true);
 assert.equal(el('toast').textContent,'');api.newSession();await api.send('你好');assert.equal(api.current().conversationId,undefined);
 assert.equal(issued.filter(x=>x.path==='/api/chat/stream').length,1);
}else if(scenario==='new'){
 const before=api.sessions.length;api.newSession();assert.equal(api.sessions.length,before+1);assert.equal(api.current().conversationId,undefined);
 assert.equal(api.sessions.filter(x=>x.conversationId).length,25);
}else if(scenario==='busy'){
 const old=api.current();api.setBusy(true);await api.selectSession(api.sessions.find(x=>x.conversationId===1));assert.equal(api.current(),old);
}else if(scenario==='history-controls'){
 const session=api.sessions.find(s=>s.conversationId===1),tid='a'.repeat(32);
 const selector={conversation_id:1,turn_id:tid,interrupt_id:'saved',options:[{order_id:'1001',product_name:'杯子',amount:89,status:'已完成',source:'demo'}]};
 const ticketMessage={id:'cached-ticket',turnId:'ui-ticket',serverMessageId:'2',workflowTurnId:tid,conversationId:1,role:'assistant',text:'请选择操作',status:'complete',toolTrace:[],
 actions:[{action_id:'b'.repeat(32),kind:'ticket',status:'offered',verified:true,origin_assistant_message_id:'2'}]};
 const message={id:'cached-selector',turnId:'ui-turn',workflowTurnId:tid,conversationId:1,role:'assistant',text:'请选择订单',status:'waiting_order',toolTrace:[],orderSelector:selector};
 Object.assign(session,{messages:[ticketMessage,message],historyLoaded:true,pendingOrder:selector,pendingVerified:true});
 const pending=api.selectSession(session);
 const find=(node,predicate)=>predicate(node)?node:node.children?.filter(x=>x&&typeof x==='object').map(x=>find(x,predicate)).find(Boolean);
 const card=find(el('messages'),n=>n.dataset?.orderId==='1001');assert.ok(card);assert.equal(card.disabled,true);
 const ticket=find(el('messages'),n=>n.dataset?.kind==='ticket');assert.ok(ticket);assert.equal(ticket.disabled,true);await ticket.click();
 await card.click();await api.resumeOrder(session,message,{order_id:'1001'});
 assert.equal(selector.selection,undefined);assert.equal(selector.request_key,undefined);
 assert.equal(ticketMessage.actions[0].verified,false);assert.equal(issued.filter(x=>x.options?.method==='POST').length,0);
 slow.resolve(response({conversation_id:'1',messages:[]}));await pending;
}else if(scenario==='legacy-citations'){
 const {restoreConversationMessages}=modules.get('conversations.js').namespace;
 const citation={number:1,chunk_id:'3',text:'旧条款',section_path:'旧条款',source_key:'review',source_version:''};
 const row={...raw(2),citations:[citation],tool_call_id:'legacy-rag'};
 for(const cache of [[],[{id:'cached',serverMessageId:'2',turnId:'old-ui',citations:[citation],toolCallId:'legacy-rag'}]]){
  const restored=restoreConversationMessages([row],cache,1)[0];assert.equal(restored.toolCallId,'legacy-rag');assert.equal(restored.citations[0].number,1);
 }
}else if(scenario==='restore'){
 const {restoreConversationMessages}=modules.get('conversations.js').namespace;
 const tid='a'.repeat(32),mid='2',aid='b'.repeat(32);
 const rows=[{...raw(2),turn_id:tid,status:'completed',actions:[{action_id:aid,kind:'ticket',status:'unknown',origin_assistant_message_id:mid}]}];
 const restored=restoreConversationMessages(rows,[],1)[0];
 assert.equal(restored.workflowTurnId,tid);assert.equal(restored.actions[0].verified,false);assert.equal(restored.actions[0].needsCheck,true);
 assert.equal(restored.serverMessageId,'2');
 const {mergeConversationList}=modules.get('conversations.js').namespace;
 const huge=mergeConversationList([],[{id:'9007199254740993',preview:'大标识'}])[0];
 assert.equal(huge.conversationId,null);assert.equal(huge.serverConversationId,'9007199254740993');
}
console.log('PASS '+scenario);
