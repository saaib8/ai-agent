import { useState } from 'react'
import type { CardLabels, OrderItemView, OrderPresentation, OrderShipmentView } from '../../api/types'
import { humanise } from '../../lib/format'

/** The order card's words from the reply's `labels`; English only as the console's fallback. */
function orderWords(labels?: CardLabels | null) {
  const fill = (text: string | undefined, values: Record<string, string>, fallback: string) =>
    Object.entries(values).reduce(
      (out, [key, value]) => out.replace(`{${key}}`, value),
      text ?? fallback,
    )
  return {
    order: labels?.order ?? 'Order',
    delivered: (date: string) => fill(labels?.order_delivered_on, { date }, 'Delivered {date}'),
    expected: (date: string) => fill(labels?.order_expected_on, { date }, 'Expected {date}'),
    shipped: (date: string) => fill(labels?.order_shipped_on, { date }, 'Shipped {date}'),
    refunded: (amount: string) => fill(labels?.order_refunded, { amount }, 'Refunded {amount}'),
    warrantyUntil: (date: string) =>
      fill(labels?.order_warranty_until, { date }, 'Warranty until {date}'),
    noLongerSold: labels?.order_no_longer_sold ?? 'No longer sold here',
    quantity: (count: string) => fill(labels?.order_quantity, { count }, 'x {count}'),
  }
}

type Words = ReturnType<typeof orderWords>

/**
 * The shopper's own order after purchase, drawn beneath the reply
 * (docs/widget-display-contract.md 6.2).
 *
 * Status words are the store's own, shown as the platform sent them; every
 * other word comes from the reply's labels. The reply already says what
 * matters, so this card only lays the same facts out: the parcels with their
 * tracking links, refunds, and each line with its warranty date. Nothing
 * here is an id of the store's.
 */
export function OrderCard({
  order,
  labels,
}: {
  order: OrderPresentation
  labels?: CardLabels | null
}) {
  const words = orderWords(labels)
  return (
    <div className="overflow-hidden rounded-2xl border border-line bg-surface shadow-card">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-4 py-3">
        <div>
          <span className="text-[11px] font-semibold uppercase tracking-wide text-muted">
            {words.order}
          </span>
          <h4 className="text-sm font-semibold text-ink" dir="auto">
            {order.number}
          </h4>
          {order.placed_at && <div className="text-[11px] text-muted">{day(order.placed_at)}</div>}
        </div>
        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          {order.status && <Pill tone="clay">{humanise(order.status)}</Pill>}
          {order.payment_status && <Pill>{humanise(order.payment_status)}</Pill>}
          {order.total && (
            <span className="text-[13px] font-semibold text-ink">
              {order.total} {order.currency ?? ''}
            </span>
          )}
        </div>
      </div>

      {order.shipments.length > 0 && (
        <ul className="divide-y divide-line border-b border-line">
          {order.shipments.map((shipment, n) => (
            <Shipment key={n} shipment={shipment} words={words} />
          ))}
        </ul>
      )}

      <ul className="divide-y divide-line">
        {order.items.map((item) => (
          <Line key={item.position} item={item} words={words} />
        ))}
      </ul>

      {order.refunds.length > 0 && (
        <div className="border-t border-line px-4 py-2 text-[12px] text-muted">
          {order.refunds.map((refund, n) => (
            <div key={n}>
              {words.refunded(`${refund.amount ?? ''} ${refund.currency ?? ''}`.trim())}
              {refund.refunded_at ? ` · ${day(refund.refunded_at)}` : ''}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function Shipment({ shipment, words }: { shipment: OrderShipmentView; words: Words }) {
  const when = shipment.delivered_at
    ? words.delivered(day(shipment.delivered_at))
    : shipment.estimated_delivery_at
      ? words.expected(day(shipment.estimated_delivery_at))
      : shipment.shipped_at
        ? words.shipped(day(shipment.shipped_at))
        : null
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-[12px]">
      <div className="flex items-center gap-2">
        {shipment.status && <Pill tone="sage">{humanise(shipment.status)}</Pill>}
        {shipment.carrier && <span className="text-ink">{shipment.carrier}</span>}
        {when && <span className="text-muted">{when}</span>}
      </div>
      {shipment.tracking_number &&
        (shipment.tracking_url ? (
          <a
            href={shipment.tracking_url}
            target="_blank"
            rel="noopener noreferrer"
            className="font-mono text-[12px] text-clay underline-offset-2 hover:underline"
          >
            {shipment.tracking_number}
          </a>
        ) : (
          <span className="font-mono text-[12px] text-ink">{shipment.tracking_number}</span>
        ))}
    </li>
  )
}

function Line({ item, words }: { item: OrderItemView; words: Words }) {
  const [imgFailed, setImgFailed] = useState(false)
  return (
    <li className="flex items-center gap-3 px-4 py-2.5">
      <div className="h-12 w-12 shrink-0 overflow-hidden rounded-lg bg-canvas">
        {!imgFailed && item.image_url ? (
          <img
            src={item.image_url}
            alt={item.title}
            onError={() => setImgFailed(true)}
            className="h-full w-full object-cover"
          />
        ) : null}
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-[13px] text-ink" dir="auto">
          <span className="text-muted">{item.position}.</span> {item.title}
          {item.variant ? <span className="text-muted"> · {item.variant}</span> : null}
        </div>
        <div className="flex flex-wrap gap-2 text-[11px] text-muted">
          <span>{words.quantity(String(item.quantity))}</span>
          {item.warranty_until && <span>{words.warrantyUntil(day(item.warranty_until))}</span>}
          {!item.available && <span>{words.noLongerSold}</span>}
        </div>
      </div>
    </li>
  )
}

function Pill({ children, tone }: { children: React.ReactNode; tone?: 'clay' | 'sage' }) {
  const look =
    tone === 'clay'
      ? 'border-clay/20 bg-clay-soft text-clay'
      : tone === 'sage'
        ? 'border-sage/20 bg-sage/12 text-sage'
        : 'border-line bg-canvas text-muted'
  return <span className={`rounded-full border px-2 py-0.5 ${look}`}>{children}</span>
}

/** An ISO timestamp as its day, as the platform's own words would read it. */
function day(iso: string): string {
  const parsed = new Date(iso)
  return Number.isNaN(parsed.getTime()) ? iso : parsed.toLocaleDateString()
}
