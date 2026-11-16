export function validateTicketPreview(value) {
  if (!value || value.kind !== 'ticket_preview' || !Number.isSafeInteger(value.conversation_id) || value.conversation_id < 1 ||
      !/^[0-9a-f]{32}$/.test(value.turn_id || '') || typeof value.interrupt_id !== 'string' || !value.interrupt_id ||
      typeof value.tool_call_id !== 'string' || !value.tool_call_id || !['售后', '投诉', '咨询'].includes(value.ticket_type) ||
      typeof value.description !== 'string' || !value.description.trim() || Array.from(value.description).length > 2000 ||
      !/^[0-9a-f]{64}$/.test(value.arguments_hash || '') || !/^[0-9a-f]{64}$/.test(value.definition_hash || '')) {
    throw new Error('工单预览信息不完整，请刷新核查。');
  }
  return value;
}

export function renderTicketPreview(container, preview, context) {
  container.replaceChildren();
  const card = document.createElement('section'); card.className = 'ticket-preview';
  const title = document.createElement('h3'); title.textContent = '确认工单信息';
  const note = document.createElement('p'); note.className = 'ticket-preview-note';
  note.textContent = preview.uncertain ? '提交结果待核查，请先核查原请求。' : '确认后提交给客服处理，取消则不创建工单。';
  const type = document.createElement('p'); type.className = 'ticket-preview-type'; type.textContent = `工单类型：${preview.ticket_type}`;
  const label = document.createElement('p'); label.className = 'ticket-preview-label'; label.textContent = '问题描述';
  const description = document.createElement('div'); description.className = 'ticket-preview-description'; description.textContent = preview.description;
  const controls = document.createElement('div'); controls.className = 'ticket-preview-controls';
  if (preview.uncertain) {
    const check = document.createElement('button'); check.type = 'button'; check.textContent = '核查提交结果';
    check.disabled = context.isBusy(); check.addEventListener('click', context.check); controls.append(check);
  } else {
    const submit = document.createElement('button'); submit.type = 'button'; submit.className = 'ticket-preview-submit';
    submit.textContent = preview.selection ? '正在核查…' : '确认提交';
    const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = '取消';
    submit.disabled = cancel.disabled = context.isBusy() || Boolean(preview.selection);
    submit.addEventListener('click', context.confirm); cancel.addEventListener('click', context.cancel); controls.append(submit, cancel);
  }
  card.append(title, note, type, label, description, controls); container.append(card);
}
