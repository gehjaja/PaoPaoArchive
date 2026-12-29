import assert from 'node:assert/strict'
import { test } from 'node:test'
import { limitChanges, sameLimit } from '../src/scenePermissions.ts'

const cuts = { second: { audience: ['甲'] }, third: { audience: [] } }
const scene = ['first', 'second', 'third']

test('keeper-only, inherited and named audiences remain distinct', () => {
  assert.ok(sameLimit(undefined, null))
  assert.ok(sameLimit(['乙', '甲'], ['甲', '乙']))
  assert.equal(sameLimit([], null), false)
  assert.equal(sameLimit([], ['甲']), false)
})

test('widening a mixed scene counts only lines that could disclose more', () => {
  assert.deepEqual(limitChanges(scene, cuts, null), {changed: ['second','third'], wider: ['second','third']})
  assert.deepEqual(limitChanges(scene, cuts, ['甲']), {changed: ['first','third'], wider: ['third']})
  assert.deepEqual(limitChanges(scene, cuts, []), {changed: ['first','second'], wider: []})
})

test('a single-line correction never touches adjacent lines', () => {
  assert.deepEqual(limitChanges(['second'], cuts, ['乙']), {changed: ['second'], wider: ['second']})
  assert.deepEqual(limitChanges(['first'], cuts, null), {changed: [], wider: []})
})
