import assert from 'node:assert/strict'
import {test} from 'node:test'
import {usageDetails} from '../src/taskUsage.ts'

test('incomplete provider reports do not imply that remaining requests were free',()=>{
  const task={calls:2,usage_reports:1,usage:{total_tokens:53}}
  const result=usageDetails(task)
  assert.match(result.text,/2 次.*1 次.*可能计费/)
  assert.match(usageDetails(task,true).text,/尚未返回/)
  assert.deepEqual(result.values,{'总令牌数':53})
})
test('display reported numbers without summing equivalent fields or inventing a currency',()=>{
  const result=usageDetails({calls:2,usage_reports:2,usage:{
    input_tokens:31,prompt_tokens:31,total_tokens:72,cost:0,total_cost:0.25,unknown:45,
  }})
  assert.deepEqual(result.values,{'输入令牌':31,'提示令牌':31,'总令牌数':72,'费用（渠道原值）':0,'总费用（渠道原值）':0.25})
  assert.match(result.text,/2 次.*2 次返回用量/)
})
test('an old failure does not supply the usage of the successful retry',()=>{
  const task={calls:1,usage:{total_tokens:53}}
  assert.deepEqual(usageDetails({...task,report_outdated:true}),{text:'',values:{}})
  assert.deepEqual(usageDetails({...task,usage_unknown:true}).values,{})
  assert.match(usageDetails({...task,usage_unknown:true}).text,/缺少/)
  assert.match(usageDetails(task).text,/仅显示/)
})
test('a known local zero stays visible and missing counters stay unknown',()=>{
  assert.equal(usageDetails({calls:0}).text,'本轮 0 次调用。')
  assert.equal(usageDetails({},false).text,'')
  assert.equal(usageDetails({calls:0},true).text,'')
  assert.doesNotMatch(usageDetails({calls:0,usage_unknown:true}).text,/0 次调用/)
  assert.doesNotMatch(usageDetails({calls:1,usage_reports:0}).text,/0 次调用/)
})
