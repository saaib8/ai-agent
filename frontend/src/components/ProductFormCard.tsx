import { useState } from 'react'
import type {
  CardLabels,
  ProductForm,
  ProductFormAction,
  ProductFormAnswer,
  ProductFormQuestion,
} from '../api/types'
import { ENGLISH } from '../lib/cardWords'

interface ProductFormCardProps {
  form: ProductForm
  labels: CardLabels | null | undefined
  /** Only the newest reply's form can be sent. */
  active: boolean
  busy: boolean
  /** The answers, and the customer's words for the chat thread. */
  onSubmit: (answer: ProductFormAction, summary: string) => void
}

/** Sara's product form: up to three questions about a kind - the budget's Up
 *  to box, options with a box to type, or the size's From and To boxes - and
 *  one button. Nothing is required (docs/product-form-plan.md). */
export function ProductFormCard({ form, labels, active, busy, onSubmit }: ProductFormCardProps) {
  const words = labels ?? ENGLISH
  const [picked, setPicked] = useState<Record<string, string[]>>({})
  const [typed, setTyped] = useState<Record<string, string>>({})
  // Only the boxes they moved: one left as it was is no bound.
  const [boxes, setBoxes] = useState<Record<string, { from?: string; to?: string }>>({})
  const [note, setNote] = useState('')
  const [sent, setSent] = useState<string | null>(null)
  const disabled = !active || busy || sent !== null

  const toggle = (question: ProductFormQuestion, key: string) =>
    setPicked((current) => {
      const chosen = current[question.kind] ?? []
      if (chosen.includes(key)) return { ...current, [question.kind]: chosen.filter((k) => k !== key) }
      return { ...current, [question.kind]: [...chosen, key].slice(-question.max_choices) }
    })

  const boxValue = (question: ProductFormQuestion, side: 'from' | 'to') => {
    const range = question.range!
    const value = boxes[question.kind]?.[side]
    if (value !== undefined) return value
    // The budget's box starts empty; the size's start at the store's range.
    if (!range.from_label) return ''
    return String(side === 'from' ? range.minimum : range.maximum)
  }

  const submit = () => {
    const answers: ProductFormAnswer[] = []
    const said: string[] = []
    for (const question of form.questions) {
      if (question.range) {
        const range = question.range
        const to = Number(boxValue(question, 'to'))
        if (!range.from_label) {
          if (to > 0) {
            answers.push({ question: question.kind, amount_to: to })
            said.push(`${range.to_label} ${to.toLocaleString()} ${range.unit}`)
          }
          continue
        }
        const moved = boxes[question.kind] ?? {}
        const from = moved.from !== undefined && Number(moved.from) > 0 ? Number(moved.from) : null
        const upTo = moved.to !== undefined && Number(moved.to) > 0 ? Number(moved.to) : null
        if (from !== null || upTo !== null) {
          answers.push({ question: question.kind, amount_from: from, amount_to: upTo })
          said.push(
            from !== null && upTo !== null
              ? `${from}–${upTo} ${range.unit}`
              : from !== null
                ? `${range.from_label ?? ''} ${from} ${range.unit}`.trim()
                : `${range.to_label} ${upTo} ${range.unit}`,
          )
        }
        continue
      }
      const keys = picked[question.kind] ?? []
      const text = typed[question.kind]?.trim() || null
      if (keys.length || text) {
        answers.push({ question: question.kind, picked: keys, text })
        said.push(...keys.map((k) => question.choices.find((c) => c.key === k)?.label ?? k))
        if (text) said.push(text)
      }
    }
    const anythingElse = note.trim() || null
    if (anythingElse) said.push(anythingElse)
    const summary = said.join(' · ') || words.product_form_sent
    setSent(summary)
    onSubmit({ form: form.number, answers, note: anythingElse }, summary)
  }

  if (sent !== null || !active) {
    if (sent === null) return null
    return (
      <div className="flex w-fit max-w-3xl items-center gap-2 rounded-full border border-line bg-surface px-3.5 py-1.5 text-sm text-ink/80 shadow-card">
        <span className="text-clay" aria-hidden="true">
          ✓
        </span>
        {sent}
      </div>
    )
  }

  const numberBox = (question: ProductFormQuestion, side: 'from' | 'to') => {
    const range = question.range!
    return (
      <input
        type="number"
        inputMode="decimal"
        step={Number(range.step)}
        min={Number(range.minimum)}
        max={Number(range.maximum)}
        value={boxValue(question, side)}
        onChange={(event) =>
          setBoxes((current) => ({
            ...current,
            [question.kind]: { ...current[question.kind], [side]: event.target.value },
          }))
        }
        disabled={disabled}
        className="w-24 rounded-xl border border-line bg-canvas/60 px-3 py-1.5 text-sm text-ink focus:border-clay/50 focus:outline-none disabled:opacity-60"
      />
    )
  }

  return (
    <div className="flex max-w-3xl animate-rise flex-col gap-3.5 rounded-2xl border border-line bg-surface p-4 shadow-card">
      {form.questions.map((question) => {
        const chosen = picked[question.kind] ?? []
        return (
          <div key={question.kind} className="flex flex-col gap-1.5">
            <div className="text-xs font-medium text-muted">
              {question.label}
              {question.choices.length > 0 && question.max_choices > 1 && (
                <span className="font-normal">
                  {' · '}
                  {words.product_form_pick_any}
                </span>
              )}
            </div>
            {question.hint && <div className="text-xs text-muted">{question.hint}</div>}
            {question.choices.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {question.choices.map((choice) => {
                  const on = chosen.includes(choice.key)
                  return (
                    <button
                      key={choice.key}
                      onClick={() => toggle(question, choice.key)}
                      disabled={disabled}
                      aria-pressed={on}
                      className={
                        'max-w-full rounded-full border px-3 py-1 text-start text-[13px] font-medium leading-snug transition focus:outline-none focus-visible:ring-2 focus-visible:ring-clay/30 disabled:cursor-not-allowed ' +
                        (on
                          ? 'border-clay bg-clay text-white'
                          : 'border-line bg-surface text-ink/80 hover:border-clay/50 hover:text-ink disabled:opacity-60')
                      }
                    >
                      {choice.label}
                    </button>
                  )
                })}
              </div>
            )}
            {question.range && (
              <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
                {question.range.from_label && (
                  <>
                    {question.range.from_label}
                    {numberBox(question, 'from')}
                  </>
                )}
                {question.range.to_label}
                {numberBox(question, 'to')}
                <span>{question.range.unit}</span>
              </div>
            )}
            {question.placeholder && (
              <input
                value={typed[question.kind] ?? ''}
                onChange={(event) =>
                  setTyped((current) => ({ ...current, [question.kind]: event.target.value }))
                }
                onKeyDown={(event) => event.key === 'Enter' && !disabled && submit()}
                disabled={disabled}
                maxLength={200}
                placeholder={question.placeholder}
                className="w-full max-w-sm rounded-xl border border-line bg-canvas/60 px-3 py-1.5 text-sm text-ink placeholder:text-muted focus:border-clay/50 focus:outline-none disabled:opacity-60"
              />
            )}
          </div>
        )
      })}
      <div className="flex flex-col gap-1.5">
        <div className="text-xs font-medium text-muted">
          {form.note_label ?? words.product_form_note}
        </div>
        <input
          value={note}
          onChange={(event) => setNote(event.target.value)}
          onKeyDown={(event) => event.key === 'Enter' && !disabled && submit()}
          disabled={disabled}
          maxLength={200}
          placeholder={form.note_placeholder ?? words.product_form_note_box}
          className="w-full max-w-sm rounded-xl border border-line bg-canvas/60 px-3 py-1.5 text-sm text-ink placeholder:text-muted focus:border-clay/50 focus:outline-none disabled:opacity-60"
        />
      </div>
      <div className="pt-0.5">
        <button
          onClick={submit}
          disabled={disabled}
          className="rounded-full bg-ink px-4 py-1.5 text-sm font-medium text-white transition hover:bg-ink/85 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {form.submit_label}
        </button>
      </div>
    </div>
  )
}
