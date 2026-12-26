import { test } from 'node:test'
import assert from 'node:assert/strict'
import { inspect, review, cosineDistance } from '../src/review.js'

test('black frame has zero contrast and motion', () => {
  assert.deepEqual(inspect([0,0,0,255]), {light:0, contrast:0, change:0})
})
test('embeddings distinguish hard changes from a lighting shift',()=>{
  assert.equal(cosineDistance([1,0],[2,0]),0)
  const frames = [[1,0],[2,0],[0,1]].map((vector,t)=>({t,vector,light:100,change:.1,contrast:50}))
  const result = review(frames,3)
  assert.deepEqual(result.shots,[{t:0,length:2},{t:2,length:1}])
  assert.equal(result.usingVision,true)
  assert.equal(result.experiment.t,2)
})
test('static dark clips have a weak opening and no invented cuts',()=>{
  const r=review([{t:0,light:0,change:0,contrast:0}],1)
  assert.equal(r.metrics.Opening,0)
  assert.equal(r.usingVision,false)
  assert.equal(r.shots.length,1)
  assert.equal(r.insights[0].good,false)
})
