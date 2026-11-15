import { restoredActions } from './actions.js';
const decimal=/^[1-9]\d*$/;

export function safeConversationId(value) {
  const id=String(value);
  return decimal.test(id) && Number.isSafeInteger(Number(id)) ? Number(id) : null;
}
async function read(path,signal) {
  const response=await fetch(path,{signal});
  if (!response.ok) throw new Error('历史暂时无法加载');
  return response.json();
}
export async function fetchConversations(userId,{signal}={}) {
  const payload=await read(`/api/conversations?user_id=${encodeURIComponent(userId)}`,signal);
  if (!Array.isArray(payload.conversations)) throw new Error('会话列表格式异常');
  return payload.conversations;
}
export async function fetchConversationMessages(cid,userId,{signal}={}) {
  const payload=await read(`/api/conversations/${cid}/messages?user_id=${encodeURIComponent(userId)}`,signal);
  if (String(payload.conversation_id)!==String(cid) || !Array.isArray(payload.messages)) throw new Error('历史所属会话不匹配');
  return payload.messages;
}
export function mergeConversationList(local,rows) {
  const byCid=new Map(local.filter(s=>s.conversationId || s.serverConversationId).map(s=>[String(s.serverConversationId || s.conversationId),s]));
  const drafts=local.filter(s=>!s.conversationId && !s.serverConversationId),server=[],seen=new Set();
  for (const row of rows) {
    if (!decimal.test(row.id) || seen.has(row.id)) continue;
    seen.add(row.id);
    const session=byCid.get(row.id) || {id:`server-${row.id}`,messages:[],historyLoaded:false};
    Object.assign(session,{serverConversationId:row.id,conversationId:safeConversationId(row.id),
      title:row.preview || '新的购物咨询',hasSummary:Boolean(row.has_summary),createdAt:row.created_at});
    server.push(session);
  }
  return [...drafts,...server,...local.filter(s=>(s.conversationId || s.serverConversationId) && !seen.has(String(s.serverConversationId || s.conversationId)))];
}
export function restoreConversationMessages(rows,cached=[],cid=null) {
  return rows.map(row=>{
    if (!decimal.test(row.id) || !['user','assistant'].includes(row.role) || typeof row.content!=='string') throw new Error('历史格式异常');
    const old=cached.find(m=>m.serverMessageId===row.id) || cached.find(m=>row.turn_id && m.workflowTurnId===row.turn_id && m.role===row.role);
    const message={...old,id:old?.id || `server-message-${row.id}`,turnId:old?.turnId || row.turn_id || `legacy-${row.id}`,
      serverMessageId:row.id,workflowTurnId:row.turn_id,conversationId:cid,role:row.role,text:row.content,
      toolCallId:row.tool_call_id || undefined,
      createdAt:row.created_at,status:['complete','completed','limited'].includes(row.status)?'complete':row.status,
      citations:Array.isArray(row.citations)?row.citations:[],toolTrace:old?.toolTrace || [],actions:row.actions || []};
    try {message.actions=restoredActions(message,cid).map(a=>({...a,verified:false,needsCheck:a.kind==='ticket'}));}
    catch {message.actions=[];}
    if (row.status==='metadata_invalid') message.detail='附属信息待核查，原文已恢复。';
    return message;
  });
}
