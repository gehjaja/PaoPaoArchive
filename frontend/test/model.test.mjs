import assert from 'node:assert/strict'
import { test } from 'node:test'
import { appendLogs, filterSessions, formatChange, formatParseQuality, searchMessages, sessionFieldLabel } from '../src/model.ts'

test('preserves a selected TXT list without adding identical drop selections', () => {
  const first = new File(['first'], 'one.txt', { lastModified: 1 })
  const picked = [first, new File(['second'], 'two.TXT'), new File(['no'], 'test.pdf')]
  const result = appendLogs([first], picked)
  assert.deepEqual(result.files.map(file => file.name), ['one.txt', 'two.TXT'])
  assert.equal(result.rejected, 1)
})

test('lets content review disambiguate files with identical metadata', () => {
  const first = new File(['first'], 'one.txt', { lastModified: 1 })
  const other = new File(['other'], 'one.txt', { lastModified: 1 })
  const duplicate = new File(['first'], 'one.txt', { lastModified: 1 })
  assert.deepEqual(appendLogs([first], [other, duplicate]).files, [first, other, duplicate])
})

test('filters dossier metadata, group and status, and orders ISO dates', () => {
  const entries = [
    { title: '旧灯塔', module: '近岸', status: 'complete', date: '2026-01-01' },
    { title: '地下室', module: '城里', status: 'imported', date: '2026-01-02' },
    { title: '雨后灯塔', module: '近岸', status: 'complete', date: '2026-01-03' },
  ]
  assert.deepEqual(filterSessions(entries, '灯塔', '近岸', 'complete', 'newest').map(item => item.title), ['雨后灯塔', '旧灯塔'])
})

test('uses modification date when a session date is unknown', () => {
  const entries = [
    { id: 'z', date: '未知', modified: '2026-01-01T12:00:00', title: '甲' },
    { id: 'a', date: '2026-01-02', modified: '2026-01-04T12:00:00', title: '乙' },
    { id: 'c', date: '', modified: '2026-01-03T12:00:00', title: '丙' },
  ]
  assert.deepEqual(filterSessions(entries, '', 'all', 'all', 'newest').map(item => item.title), ['丙', '乙', '甲'])
})

test('jump evidence uses an unfiltered source ID and raw filters include speaker and content', () => {
  const raw = [{ id: 7, speaker: '守密人', text: '下雨', kind: 'story' }, { id: 9, speaker: 'Dice', text: '侦查 21', kind: 'dice' }]
  assert.deepEqual(searchMessages(raw, 'dice', 'all').map(item => item.id), [9])
  assert.deepEqual(searchMessages(raw, '下雨', 'dice'), [])
  assert.equal(formatChange({ delta: -3, value: null }), '−3')
  assert.equal(formatChange(0), '0')
})

test('parse summary distinguishes structured checks from all dice messages', () => {
  const quality = { speakers: 8, checks: 59, dice: 63, ooc: 210, unmatched: 0, format: 'angle' }
  assert.equal(formatParseQuality(quality), '发言人 8 位 · 检定 59 次 · 掷骰消息 63 条 · 场外 210 条 · 未识别发言人 0 条')
  assert.equal(formatParseQuality({ ...quality, dice: 59 }), '发言人 8 位 · 检定 59 次 · 场外 210 条 · 未识别发言人 0 条')
})

test('dossier metadata distinguishes pending extraction from an analyzed unknown value', () => {
  const imported = { status: 'imported', module: '旧灯塔', era: '未知', ending: '' }
  assert.equal(sessionFieldLabel(imported, 'module'), '旧灯塔')
  assert.equal(sessionFieldLabel(imported, 'era'), '时代待分析')
  assert.equal(sessionFieldLabel({ ...imported, status: 'queued' }, 'ending'), '结局待分析')
  assert.equal(sessionFieldLabel({ ...imported, status: 'complete' }, 'era'), '时代未知')
})
