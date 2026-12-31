import { useState } from 'react'
import type { CardLabels, FitForm, FitFormAction } from '../api/types'
import { ENGLISH } from '../lib/cardWords'

interface FitFormCardProps {
  form: FitForm
  labels: CardLabels | null | undefined
  /** Only the newest reply's form can be sent. */
  active: boolean
  busy: boolean
  /** The answers, and the customer's words for the chat thread. */
  onSubmit: (answer: FitFormAction, summary: string) => void
}

/** Nora's fit form beneath her reply: which room (only while unknown), the
 *  room's length and width, a note - Check fit or Skip for now
 *  (docs/fit-form-plan.md). */
export function FitFormCard({ form, labels, active, busy, onSubmit }: FitFormCardProps) {
  const words = labels ?? ENGLISH
  const [room, setRoom] = useState<string | null>(null)
  const [sides, setSides] = useState<{ length: string; width: string }>({ length: '', width: '' })
  const [note, setNote] = useState('')
  const [needSize, setNeedSize] = useState(false)
  const [sent, setSent] = useState<string | null>(null)
  const disabled = !active || busy || sent !== null

  const length = Number(sides.length) > 0 ? Number(sides.length) : null
  const width = Number(sides.width) > 0 ? Number(sides.width) : null

  const check = () => {
    // Both sides are what a fit is checked against: never sent without them.
    if (length === null || width === null) {
      setNeedSize(true)
      return
    }
    const roomLabel = form.room_choices.find((c) => c.key === room)?.label
    const typed = note.trim()
    const summary = [
      words.fit_form_sent,
      ...(roomLabel ? [roomLabel] : []),
      `${length} × ${width} ${form.dimensions.unit}`,
      ...(typed ? [typed] : []),
    ].join(' · ')
    setSent(summary)
    onSubmit(
      { form: form.number, room, length_m: length, width_m: width, note: typed || null },
      summary,
    )
  }

  const skip = () => {
    setSent(words.fit_form_skipped)
    onSubmit({ form: form.number, skip: true }, words.fit_form_skipped)
  }

  // Once sent, the form folds into one line of what was chosen. An older form
  // never sent from this view says nothing: the reply below it does.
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

  return (
    <div className="flex max-w-3xl animate-rise flex-col gap-3.5 rounded-2xl border border-line bg-surface p-4 shadow-card">
      <div className="text-sm font-medium text-ink">{form.title}</div>
      {form.room_label && form.room_choices.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <div className="text-xs font-medium text-muted">{form.room_label}</div>
          <div className="flex flex-wrap gap-1.5">
            {form.room_choices.map((choice) => {
              const on = room === choice.key
              return (
                <button
                  key={choice.key}
                  onClick={() => setRoom(on ? null : choice.key)}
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
        </div>
      )}
      <div className="flex flex-col gap-1.5">
        <div className={'text-xs font-medium ' + (needSize ? 'text-red-600' : 'text-muted')}>
          {form.size_label} *
        </div>
        <div className="flex flex-wrap gap-3">
          {(['length', 'width'] as const).map((side) => (
            <label key={side} className="flex flex-col gap-1 text-xs text-muted">
              {side === 'length' ? form.dimensions.length_label : form.dimensions.width_label}
              <div className="flex items-center gap-1.5">
                <input
                  type="number"
                  inputMode="decimal"
                  step={Number(form.dimensions.step)}
                  min={Number(form.dimensions.minimum)}
                  max={Number(form.dimensions.maximum)}
                  value={sides[side]}
                  onChange={(event) => {
                    setSides((current) => ({ ...current, [side]: event.target.value }))
                    setNeedSize(false)
                  }}
                  onKeyDown={(event) => event.key === 'Enter' && !disabled && check()}
                  disabled={disabled}
                  className="w-24 rounded-xl border border-line bg-canvas/60 px-3 py-1.5 text-sm text-ink focus:border-clay/50 focus:outline-none disabled:opacity-60"
                />
                <span className="text-sm text-muted">{form.dimensions.unit}</span>
              </div>
            </label>
          ))}
        </div>
        {needSize && <div className="text-xs text-red-600">{form.size_needed}</div>}
      </div>
      <div className="flex flex-col gap-1.5">
        <div className="text-xs font-medium text-muted">{form.note_label}</div>
        <input
          value={note}
          onChange={(event) => setNote(event.target.value)}
          onKeyDown={(event) => event.key === 'Enter' && !disabled && check()}
          disabled={disabled}
          maxLength={200}
          placeholder={form.note_placeholder}
          className="w-full max-w-xs rounded-xl border border-line bg-canvas/60 px-3 py-1.5 text-sm text-ink placeholder:text-muted focus:border-clay/50 focus:outline-none disabled:opacity-60"
        />
      </div>
      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        <button
          onClick={check}
          disabled={disabled}
          className="rounded-full bg-ink px-4 py-1.5 text-sm font-medium text-white transition hover:bg-ink/85 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {form.submit_label}
        </button>
        <button
          onClick={skip}
          disabled={disabled}
          className="rounded-full border border-line px-4 py-1.5 text-sm font-medium text-ink/80 transition hover:border-clay/50 hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
        >
          {form.skip_label}
        </button>
      </div>
    </div>
  )
}
