export type TaskUsage = {
  calls?: number
  usage?: Record<string, number>
  usage_reports?: number
  usage_unknown?: boolean
  report_outdated?: boolean
}

const labels:Record<string,string> = {
  total_tokens: '总令牌数', prompt_tokens: '提示令牌', completion_tokens: '生成令牌',
  input_tokens: '输入令牌', output_tokens: '输出令牌',
  cost: '费用（渠道原值）', total_cost: '总费用（渠道原值）',
}

export function usageDetails(task:TaskUsage, active=false) {
  const values:Record<string,number> = {}
  if(task.report_outdated) return {text:'', values}
  if(task.usage_unknown) return {text:'旧记录缺少本次用量，请以渠道账单为准。', values}
  const calls=task.calls??0
  if(!calls) return {text:task.calls===0&&!active?'本轮 0 次调用。':'',values}
  // Only show fields the provider actually returned. Input and prompt counts
  // can refer to the same tokens, so never add them together.
  for(const [key,value] of Object.entries(task.usage??{})){
    if(labels[key] && Number.isFinite(value) && value>=0) values[labels[key]]=value
  }
  const reported=task.usage_reports
  const count='本次调用 '+calls+' 次'
  if(reported===undefined){
    return {text:count+'，仅显示已返回的用量。',values}
  }
  const partial=reported<calls
    ? active?'，部分用量尚未返回。':'，未返回用量的请求仍可能计费。'
    : '。'
  return {text:count+'，其中 '+reported+' 次返回用量'+partial,values}
}
