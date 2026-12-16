import { useState } from 'react'
import type { CardLabels, GroundedProduct } from '../../api/types'
import { cardWords } from '../../lib/cardWords'
import { ProductCard } from './ProductCard'
import type { AlternativePick, CardCompare, CardLike, CardSelect } from './ProductCard'

export interface SearchRefineControls {
  /** Drop one product and re-run, so it does not come back. */
  onExclude: (product: GroundedProduct) => void
}

interface ProductGridProps {
  products: GroundedProduct[]
  /** Present while choosing a room replacement: each card gains a "Use this". */
  pick?: AlternativePick
  /** Present on the latest search grid: a per-card "not this one". Absent
   *  while picking a room replacement. */
  refine?: SearchRefineControls
  /** Present on the search results on screen: each card can be ticked. */
  selection?: GridSelection
  /** Present on search results: each card can be checked for comparison. */
  compare?: GridCompare
  /** Present when cards can be liked: which are, by card number. */
  likes?: GridLikes
  /** Present when a similarity search can start from any card. */
  onMoreLikeThis?: (product: GroundedProduct) => void
  /** Present when a card can be staged in a room of its own. */
  onVisualize?: (product: GroundedProduct) => void
  busy?: boolean
  /** The reply's words around each card (`ChatResponse.labels`). */
  labels?: CardLabels | null
  /** A chat search: draw this many first, Show more revealing as many more
   *  each tap (`presentation.shown_first`). Absent: draw them all. */
  shownFirst?: number | null
  /** Once every card shows, the ways on: absent ones are not drawn. */
  onSimilar?: () => void
  onDifferent?: () => void
}

/** Which cards are liked, by card number, and how to toggle one. */
export interface GridLikes {
  likedOrdinals: ReadonlySet<number>
  onToggle: (product: GroundedProduct) => void
}

/** Which cards are checked for comparison, and which may still be. */
export interface GridCompare {
  compareFor: (product: GroundedProduct) => CardCompare | undefined
}

/** Which cards are picked, by card number, and how to tick one. */
export interface GridSelection {
  pickedOrdinals: ReadonlySet<number>
  onToggle: (product: GroundedProduct) => void
}

export function ProductGrid({
  products,
  pick,
  refine,
  selection,
  compare,
  likes,
  onMoreLikeThis,
  onVisualize,
  busy,
  labels,
  shownFirst,
  onSimilar,
  onDifferent,
}: ProductGridProps) {
  const step = shownFirst && shownFirst > 0 ? shownFirst : products.length
  const [showing, setShowing] = useState(step)
  if (products.length === 0) return null
  const visible = products.slice(0, showing)
  return (
    <div className="flex flex-col gap-2.5">
      {pick && !pick.adds && (
        <div className="rounded-xl border border-clay/25 bg-clay-soft/50 px-3.5 py-2 text-xs font-medium text-clay">
          Choose a replacement {pick.role} — tap “Use this” on the one you like, and I&apos;ll rebuild the
          room around it.
        </div>
      )}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {visible.map((p) => (
          <ProductCard
            key={p.grounding_ref}
            product={p}
            pick={pick}
            onExclude={refine?.onExclude}
            select={cardSelect(p, selection, !!busy)}
            compare={compare?.compareFor(p)}
            like={cardLike(p, likes)}
            onMoreLikeThis={onMoreLikeThis}
            onVisualize={onVisualize}
            busy={busy}
            labels={labels}
          />
        ))}
      </div>
      {showing < products.length && (
        <button
          type="button"
          onClick={() => setShowing((n) => n + step)}
          className="self-center rounded-full border border-ink/15 px-4 py-1.5 text-xs font-medium text-ink/80 hover:bg-ink/5"
        >
          {cardWords(labels).tile.showMore}
        </button>
      )}
      {showing >= products.length && (onSimilar || onDifferent) && (
        <div className="flex flex-wrap justify-center gap-2">
          {onSimilar && (
            <button
              type="button"
              onClick={onSimilar}
              disabled={busy}
              className="rounded-full border border-ink/15 px-4 py-1.5 text-xs font-medium text-ink/80 hover:bg-ink/5 disabled:opacity-50"
            >
              {cardWords(labels).tile.showSimilar}
            </button>
          )}
          {onDifferent && (
            <button
              type="button"
              onClick={onDifferent}
              disabled={busy}
              className="rounded-full border border-ink/15 px-4 py-1.5 text-xs font-medium text-ink/80 hover:bg-ink/5 disabled:opacity-50"
            >
              {cardWords(labels).tile.showDifferent}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

function cardLike(product: GroundedProduct, likes: GridLikes | undefined): CardLike | undefined {
  if (!likes || product.presented_ordinal == null) return undefined
  return { liked: likes.likedOrdinals.has(product.presented_ordinal), onToggle: likes.onToggle }
}

function cardSelect(
  product: GroundedProduct,
  selection: GridSelection | undefined,
  busy: boolean,
): CardSelect | undefined {
  if (!selection || product.presented_ordinal == null) return undefined
  return {
    picked: selection.pickedOrdinals.has(product.presented_ordinal),
    onToggle: selection.onToggle,
    disabled: busy,
  }
}
