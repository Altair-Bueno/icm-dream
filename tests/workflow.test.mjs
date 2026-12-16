import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

const source = readFileSync(new URL('../workflows/dream.js', import.meta.url), 'utf8').replace(/^export const meta/m, 'const meta')
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor
const workflow = new AsyncFunction('args', 'agent', 'parallel', 'pipeline', 'log', source)

const parallel = (tasks) => Promise.all(tasks.map((task) => task().catch(() => null)))
const pipeline = (items, ...stages) =>
  Promise.all(
    items.map(async (item, index) => {
      let value = item
      for (const stage of stages) value = await stage(value, item, index)
      return value
    }),
  )

const QUESTION = { question: 'Is it on?', ids: ['A'], checked: ['calendar: nothing'] }

async function run(groups, answers, options = {}) {
  const calls = []
  const agent = async (prompt, { label }) => {
    calls.push({ label, prompt })
    const key = Object.keys(answers).find((name) => label.includes(name))
    if (key) return answers[key]
    if (label.includes('judge')) return { actions: 1, questions: [] }
    if (label.includes('verify')) return { actions: 1, accepted: true, corrections: [], questions: [] }
    if (label === 'after-files') return { ok: true, sweep: ['/d/sweep-01.md'] }
    if (label.includes('memoir') || label.includes('sweep')) return { specs: [], notes: [] }
    if (label.includes('feedback')) return { file: null, records: 0 }
    return { findings: [] }
  }
  const args = { dir: '/d', script: '/s/scripts/dream.py', memoirs: true, feedback: true, groups, ...options }
  const result = await workflow(args, agent, parallel, pipeline, () => {})
  return { result, labels: calls.map((call) => call.label), calls }
}

const files = (count) => Array.from({ length: count }, (_, i) => `/d/memories-0${i + 1}.md`)
const found = (...ids) => ({ findings: [{ kind: 'conflict', ids, why: 'x' }] })

test('a quiet store needs no plan, question or after files', async () => {
  const { result, labels } = await run([{ name: 'shared', files: files(1) }], {})
  assert.deepEqual(result.accepted, { plans: [], memoirs: [], feedback: [] })
  assert.equal(result.openQuestions, 0)
  assert.deepEqual(labels, ['shared:related', 'shared:claims', 'shared:memoir', 'shared:feedback'])
})

test('large groups are split evenly and get a reader across the parts', async () => {
  const { labels } = await run([{ name: 'big', files: files(7) }], {})
  assert.deepEqual(labels.filter((label) => /related|across/.test(label)), ['big:related:1', 'big:related:2', 'big:related:3', 'big:across'])
})

test('open questions pass one shared filter that sees every answer', async () => {
  const { result, calls } = await run(
    [{ name: 'one', files: files(1) }, { name: 'two', files: files(1) }],
    {
      ':related': found('A', 'B'),
      'one:resolve': { actions: 0, answers: [], questions: [QUESTION], unverifiable: [] },
      'two:resolve': { actions: 1, answers: ['It is on, see the agenda'], questions: [], unverifiable: [] },
      judge: { actions: 1, questions: [QUESTION] },
      ask: { actions: 1, questions: 0 },
    },
  )
  const ask = calls.filter((call) => call.label === 'ask')
  assert.equal(ask.length, 1)
  assert.match(ask[0].prompt, /It is on, see the agenda/)
  assert.match(ask[0].prompt, /Is it on\?/)
  assert.equal(result.openQuestions, 0)
  assert.ok(result.accepted.plans.includes('/d/plan-final-resolved.json'))
})

test('a plan that was not accepted is reported, not counted as accepted', async () => {
  const { result } = await run([{ name: 'one', files: files(1) }], {
    ':related': found('A'),
    verify: { actions: 2, accepted: false, corrections: [], questions: [] },
  })
  assert.deepEqual(result.accepted.plans, [])
  assert.deepEqual(result.unverified, ['/d/plan-one-1.json'])
})

test('memories flagged as secrets never reach a judge', async () => {
  const { result, calls } = await run([{ name: 'one', files: files(1) }], {
    ':related': { findings: [{ kind: 'secret', ids: ['S'], why: 'token' }, { kind: 'conflict', ids: ['S', 'A'], why: 'x' }] },
  })
  assert.deepEqual(result.flagged, ['S'])
  const judge = calls.find((call) => call.label.includes('judge'))
  assert.match(judge.prompt, /"ids":\["A"\]/)
})

test('no prompt assumes a code host', async () => {
  const { calls } = await run([{ name: 'one', files: files(1), sources: ['calendar (3 memories)'] }], {
    ':related': found('A'),
    judge: { actions: 1, questions: [QUESTION] },
    resolve: { actions: 0, answers: [], questions: [QUESTION], unverifiable: [] },
    ask: { actions: 0, questions: 1 },
  })
  for (const { prompt } of calls) assert.doesNotMatch(prompt, /github|gitlab|\bglab\b|\bgh\b|repositor/i)
  assert.match(calls.find((call) => call.label.includes('claims')).prompt, /calendar \(3 memories\)/)
})
