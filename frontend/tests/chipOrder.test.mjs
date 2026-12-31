import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import ts from 'typescript'

const source = readFileSync(new URL('../src/lib/chipOrder.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
})
const { filledFirst } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

const kind = { label: 'Rugs', value: 'Show me rugs', product_action: { kind: 'companion' } }
const add = { label: 'Add 2nd to cart', value: 'Add the 2nd one to my cart', highlight: true }
const compare = { label: 'Compare 1st and 2nd', value: 'Compare the 1st and 2nd ones' }

test('The filled chip leads, even after the kinds are put first', () => {
  const labels = filledFirst([kind, add, compare]).map((c) => c.label)
  assert.deepEqual(labels, ['Add 2nd to cart', 'Rugs', 'Compare 1st and 2nd'])
})

test('With nothing filled the order is kept', () => {
  const labels = filledFirst([kind, compare]).map((c) => c.label)
  assert.deepEqual(labels, ['Rugs', 'Compare 1st and 2nd'])
})
