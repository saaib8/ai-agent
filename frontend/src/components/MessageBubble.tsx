import type {
  BriefAnswerAction,
  ProductFormAction,
  RoomFormAction,
  BriefChip,
  BundleAction,
  SearchAction,
  ChatResponse,
  GroundedProduct,
  ProductAction,
  RenderView,
} from '../api/types'
import type { RejectedRef } from '../hooks/useChat'
import type { ReplyChoice } from '../api/types'
import { BriefBar } from './BriefBar'
import { BriefCard } from './BriefCard'
import { ProductFormCard } from './ProductFormCard'
import { RoomFormCard } from './RoomFormCard'
import { HelpIcon } from './icons'
import { ComparisonTable } from './presentation/ComparisonTable'
import { FocusCard } from './presentation/FocusCard'
import { ProductGrid } from './presentation/ProductGrid'
import { KindCards, kindsOnCards } from './presentation/KindCards'
import type {
  GridCompare,
  GridLikes,
  GridSelection,
  SearchRefineControls,
} from './presentation/ProductGrid'
import { RoomBundle, newSpendText } from './presentation/RoomBundle'
import { RoomRender } from './presentation/RoomRender'
import { PiecePicker } from './PiecePicker'
import { QuickReplies } from './QuickReplies'
import { RawJson } from './RawJson'
import { SupportChannels } from './SupportChannels'
import { OrderCard } from './presentation/OrderCard'
import { cardWords } from '../lib/cardWords'
import { agentLook } from '../lib/agents'

export function UserBubble({
  text,
  rejected,
  imageUrl,
}: {
  text: string
  rejected?: RejectedRef
  /** A photo they sent with the message. */
  imageUrl?: string
}) {
  // A "Not this one" tap: show the product that was dismissed, so the thread
  // makes clear what was passed on rather than a bare line of text.
  if (rejected) {
    return (
      <div className="flex animate-rise justify-end">
        <div className="flex max-w-[80%] items-center gap-3 rounded-2xl rounded-br-md border border-line bg-surface px-3 py-2.5 shadow-card">
          <div className="h-11 w-11 shrink-0 overflow-hidden rounded-lg bg-canvas">
            {rejected.imageUrl && (
              <img
                src={rejected.imageUrl}
                alt=""
                className="h-full w-full object-cover opacity-55"
              />
            )}
          </div>
          <div className="min-w-0">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted">
              {rejected.label ?? 'Not this one'}
            </div>
            <div className="truncate text-sm text-ink line-through decoration-muted/50">
              {rejected.name}
            </div>
          </div>
        </div>
      </div>
    )
  }
  return (
    <div className="flex animate-rise flex-col items-end gap-1.5">
      {imageUrl && (
        <img
          src={imageUrl}
          alt="Your photo"
          className="max-h-56 max-w-[70%] rounded-2xl rounded-br-md border border-line object-cover shadow-card"
        />
      )}
      {/* A photo sent on its own has no words: no empty bubble under it. */}
      {text && (
        <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-ink px-4 py-2.5 text-[15px] leading-relaxed text-white shadow-card">
          {text}
        </div>
      )}
    </div>
  )
}

export function ZoryAvatar() {
  return (
    <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-clay font-display text-sm font-semibold text-white">
      Z
    </div>
  )
}

/** "Sara → Salman" when more than one agent worked on the turn; null otherwise. */
function handoffLine(data: ChatResponse): string | null {
  const handoffs = data.workflow?.handoffs ?? []
  if (handoffs.length < 2) return null
  return handoffs.map((agent) => agentLook(agent).name).join(' → ')
}

/** The agent who wrote a reply: Sara, Nora, Salman or Faysal. */
export function AgentAvatar({ agent }: { agent?: string | null }) {
  const look = agentLook(agent)
  return (
    <div
      aria-hidden
      className={`mt-5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full font-display text-sm font-semibold ${look.avatar}`}
    >
      {look.initial}
    </div>
  )
}

interface AssistantBubbleProps {
  data: ChatResponse
  busy?: boolean
  /** Start swapping a room piece: opens the alternatives picker for that role. */
  onSwapStart?: (bundleOrdinal: number, role: string) => void
  onRemovePiece?: (bundleOrdinal: number, role: string) => void
  /** Present only while choosing a replacement: turns product cards into pickers. */
  pick?: { role: string; onPick: (alternativeOrdinal: number) => void }
  /** Present only on the latest search grid: "different options" and per-card exclude. */
  refine?: SearchRefineControls
  /** Present on the search results on screen: tick cards into the picks. */
  selection?: GridSelection
  /** Present on the search results on screen: check cards to compare. */
  compare?: GridCompare
  /** Present on the search results on screen when cards can be liked. */
  likes?: GridLikes
  /** Present on the search results on screen: a similarity search from a card. */
  onMoreLikeThis?: (product: GroundedProduct) => void
  /** Present on the search results on screen: stage a card in a room of its own. */
  onVisualizeProduct?: (product: GroundedProduct) => void
  /** Tappable answers for the follow-up question, on the latest turn only. */
  quickReplies?: ReplyChoice[]
  onQuickReply?: (value: string, action?: ProductAction | null, bundle?: BundleAction | null, search?: SearchAction | null) => void
  /** Present on the current room package only: render it from a view. */
  onVisualize?: (view: RenderView, viewLabel: string) => void
  /** Present on the current room package only: place it in the customer's
   *  own room - a new photo, or (null) the one the session keeps. */
  onVisualizeInRoom?: (file: File | null) => void
  /** The room photo the session keeps, to show beside that button. */
  roomPhotoPreview?: string | null
  /** Present on the current room package only: put its pieces in the cart. */
  onAddRoomToCart?: () => void
  /** This turn's room package went into the cart since: draw it as a record. */
  roomInCart?: boolean
  /** Present while this turn's render can be drawn again from another view. */
  onRerender?: (view: RenderView, viewLabel: string) => void
  /** A catalogue render: reopen the catalogue with its pieces. */
  onEditSelection?: () => void
  /** A render on this turn no longer matches the room package. */
  renderOutdated?: boolean
  /** The most recent assistant turn: only it offers interactive pickers. */
  latest?: boolean
  /** Answers tapped on a card of questions, sent as a search. */
  onBriefSubmit?: (answer: BriefAnswerAction | null, summary: string) => void
  onRoomFormSubmit?: (answer: RoomFormAction, summary: string) => void
  onProductFormSubmit?: (answer: ProductFormAction, summary: string) => void
  /** ✕ on one of the chips naming what the search on screen uses. */
  onDropChip?: (chip: BriefChip) => void
  /** This turn's list is still the one on screen: its chips and Narrow down stay. */
  showBrief?: boolean
  /** Choose, turn down or see more of the seating combinations - latest turn only. */
  onCombination?: (op: 'choose' | 'dismiss' | 'more', position: number | null) => void
  /** While this turn's reply types out: how many characters to show so far. */
  revealedLen?: number
  /** This turn's reply is still typing out; its products and chips wait for it. */
  revealing?: boolean
}

export function AssistantBubble({
  data,
  busy,
  onSwapStart,
  onRemovePiece,
  pick,
  refine,
  selection,
  likes,
  onMoreLikeThis,
  onVisualizeProduct,
  compare,
  quickReplies: allReplies,
  onQuickReply,
  onVisualize,
  onVisualizeInRoom,
  roomPhotoPreview = null,
  onAddRoomToCart,
  roomInCart,
  onRerender,
  onEditSelection,
  renderOutdated = false,
  latest,
  onBriefSubmit,
  onRoomFormSubmit,
  onProductFormSubmit,
  onDropChip,
  onCombination,
  showBrief,
  revealedLen,
  revealing,
}: AssistantBubbleProps) {
  const { response, presentation } = data
  // While this turn is typing out, show only the revealed prefix of the reply.
  const shownMessage =
    revealedLen != null ? response.message.slice(0, revealedLen) : response.message
  const hasProducts = !!presentation?.products?.length
  // Only search results are the list a tick or "Not this one" counts into.
  // Picks shown back, or a single product, would act on the list behind them.
  const isResultList = presentation?.product_source === 'search'
  // A single card drawn from the list on screen - the one an agent
  // recommends - carries its place on that list, so its buttons act there.
  const cardOfList =
    presentation?.product_source === 'detail' && presentation.list_revision != null
  const actsOnCards = isResultList || cardOfList || presentation?.product_source === 'liked'
  const focus = presentation?.focus ?? null
  // The grid of what goes with a pick is drawn as small kind cards; a kind
  // chip a card already stands for is not drawn a second time.
  const kindCards = !!presentation?.kind_cards && hasProducts
  const onCards = kindCards ? kindsOnCards(presentation!.products) : new Set<string>()
  const quickReplies = (allReplies ?? []).filter(
    (r) => !(r.product_action?.kind === 'companion' && onCards.has(r.product_action.subcategory)),
  )
  // Chips that run an action - the companions of a product - belong under the
  // cards they extend; plain answers to a question stay beside the question.
  // Offered beside a pick with nothing searched, the kinds and "No thanks"
  // are one row under the pick.
  const offering =
    !!focus && !hasProducts && (quickReplies ?? []).some((r) => r.product_action)
  // "Shall I add it to your cart?" (Yes / Not now) and, after the store
  // refused a piece, "see similar ones instead?" (Show similar ones / Keep
  // browsing) - their chips answer the question, so they stay together beside
  // it, the one carrying an action included. Never "also goes well with it".
  const answersQuestion = (quickReplies ?? []).some(
    (r) => r.product_action?.kind === 'add_to_cart' || r.product_action?.kind === 'more_like_this',
  )
  // A reply whose chips mix the kinds it offers ("Rugs", a button) with plain
  // answers ("Design the whole room") is one set of answers to its question:
  // one row beside the question, the kinds first - split, the plain answers
  // sat beside the question with nothing on screen to do with them.
  const mixed =
    !answersQuestion &&
    !offering &&
    (quickReplies ?? []).some((r) => r.product_action) &&
    (quickReplies ?? []).some((r) => !r.product_action)
  const textReplies = answersQuestion
    ? quickReplies ?? []
    : offering
      ? []
      : mixed
        ? [
            ...(quickReplies ?? []).filter((r) => r.product_action),
            ...(quickReplies ?? []).filter((r) => !r.product_action),
          ]
        : (quickReplies ?? []).filter((r) => !r.product_action)
  const actionReplies = answersQuestion || mixed
    ? []
    : offering
      ? quickReplies ?? []
      : (quickReplies ?? []).filter((r) => r.product_action)
  const hasComparison = !!presentation?.comparison
  const hasRoom = !!presentation?.room
  const render = presentation?.render ?? null
  const seatingBundles = presentation?.seating_bundles ?? []
  // Every word around the reply, from the server as the widget gets them.
  const words = cardWords(data.labels)
  const roomWords = words.room
  const brief = presentation?.brief ?? null
  // "Help me narrow these down" is the turn's question: the card opens with its
  // questions showing and stays as a record, like a card of questions. Beside
  // results it is folded, and only beside the latest list.
  const askedToNarrow = brief?.mode === 'narrow' && !hasProducts
  const briefCard = brief && onBriefSubmit && (
    <BriefCard
      brief={brief}
      labels={data.labels}
      active={!!latest}
      opened={askedToNarrow}
      busy={!!busy}
      onSubmit={onBriefSubmit}
    />
  )
  const narrowDown = presentation?.narrow_down ?? null
  const chips = presentation?.brief_chips ?? []

  return (
    <div className="flex animate-rise gap-3">
      <AgentAvatar agent={data.agent} />
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <div className="-mb-2 text-xs font-medium text-muted">
          {handoffLine(data) ?? agentLook(data.agent).name}
        </div>
        <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-tl-md border border-line bg-surface px-4 py-2.5 text-[15px] leading-relaxed text-ink shadow-card">
          {shownMessage}
          {revealing && <span className="ml-0.5 animate-pulse text-clay">▍</span>}
        </div>

        {!revealing && (
          <>
        {response.follow_up_question && (
          <div className="flex max-w-[85%] items-start gap-2.5 rounded-xl border border-clay/15 bg-clay-soft/40 px-3.5 py-2.5">
            <HelpIcon size={16} className="mt-0.5 shrink-0 text-clay" />
            <div className="text-sm leading-relaxed text-ink">{response.follow_up_question}</div>
          </div>
        )}

        {presentation?.order && <OrderCard order={presentation.order} labels={data.labels} />}

        <SupportChannels support={presentation?.support} />

        {textReplies.length > 0 && onQuickReply && !kindCards && (
          <QuickReplies
            replies={textReplies}
            onPick={onQuickReply}
            disabled={!!busy}
            label={words.chips.quickReply}
          />
        )}

        {latest && presentation?.piece_picker && onQuickReply && (
          <PiecePicker picker={presentation.piece_picker} onSend={onQuickReply} disabled={!!busy} />
        )}

        {brief?.mode === 'ask' && briefCard}

        {presentation?.room_form && onRoomFormSubmit && (
          <RoomFormCard
            form={presentation.room_form}
            labels={data.labels}
            active={!!latest}
            busy={!!busy}
            onSubmit={onRoomFormSubmit}
          />
        )}

        {presentation?.product_form && onProductFormSubmit && (
          <ProductFormCard
            form={presentation.product_form}
            labels={data.labels}
            active={!!latest}
            busy={!!busy}
            onSubmit={onProductFormSubmit}
          />
        )}

        {focus && <FocusCard product={focus} labels={data.labels} />}
        {kindCards && (
          <KindCards
            products={presentation!.products}
            names={presentation!.kind_names ?? {}}
            chips={allReplies ?? []}
            onPick={onQuickReply ? (value, action) => onQuickReply(value, action) : undefined}
            busy={!!busy}
          />
        )}
        {/* With kind cards, the remaining chips (the whole room, another sofa)
            follow the cards on the same left edge, the next steps after them. */}
        {kindCards && textReplies.length > 0 && onQuickReply && (
          <QuickReplies replies={textReplies} onPick={onQuickReply} disabled={!!busy} label={null} />
        )}
        {hasProducts && !kindCards && (
          <ProductGrid
            products={presentation!.products}
            pick={pick}
            refine={isResultList ? refine : undefined}
            selection={actsOnCards ? selection : undefined}
            likes={actsOnCards ? likes : undefined}
            onMoreLikeThis={actsOnCards ? onMoreLikeThis : undefined}
            onVisualize={actsOnCards ? onVisualizeProduct : undefined}
            compare={isResultList ? compare : undefined}
            busy={busy}
            labels={data.labels}
            shownFirst={presentation!.shown_first}
            onSimilar={
              latest && presentation!.similar_options && onQuickReply
                ? () => onQuickReply(cardWords(data.labels).tile.showSimilar, null, null, { kind: 'more_options' })
                : undefined
            }
            onDifferent={
              latest && presentation!.different_options && onQuickReply
                ? () =>
                    onQuickReply(cardWords(data.labels).tile.showDifferent, null, null, {
                      kind: 'different_options',
                    })
                : undefined
            }
          />
        )}
        {brief?.mode === 'narrow' && (latest || askedToNarrow) && briefCard}
        {showBrief && (chips.length > 0 || narrowDown) && (
          <div className="flex flex-col gap-2">
            {chips.length > 0 && onDropChip && (
              <BriefBar chips={chips} labels={data.labels} busy={!!busy} onDrop={onDropChip} />
            )}
            {narrowDown && onBriefSubmit && (
              <BriefCard
                key={narrowDown.card}
                brief={narrowDown}
                labels={data.labels}
                active
                busy={!!busy}
                onSubmit={onBriefSubmit}
              />
            )}
          </div>
        )}
        {actionReplies.length > 0 && onQuickReply && (
          <QuickReplies
            replies={actionReplies}
            onPick={onQuickReply}
            disabled={!!busy}
            label={offering ? words.chips.goesWellWithIt : words.chips.alsoGoesWellWithIt}
          />
        )}
        {hasComparison && (
          <ComparisonTable comparison={presentation!.comparison!} labels={data.labels} />
        )}
        {hasRoom && (
          <RoomBundle
            room={roomInCart ? { ...presentation!.room!, in_cart: true } : presentation!.room!}
            labels={data.labels}
            onSwapStart={onSwapStart}
            onRemovePiece={onRemovePiece}
            busy={busy}
            onVisualize={onVisualize}
            onVisualizeInRoom={onVisualizeInRoom}
            roomPhotoPreview={roomPhotoPreview}
            onAddAllToCart={onAddRoomToCart}
          />
        )}
        {render && (
          <RoomRender
            render={render}
            outdated={renderOutdated}
            busy={busy}
            onRerender={onRerender}
            onEdit={onEditSelection}
            labels={data.labels}
          />
        )}

        {presentation?.chosen_seating && (
          <RoomBundle
            room={presentation.chosen_seating}
            label={roomWords.yourSeating}
            labels={data.labels}
            hideStatus
          />
        )}
        {seatingBundles.length > 0 && (
          <div className="flex flex-col gap-2.5">
            {seatingBundles.map((bundle, index) => (
              <RoomBundle
                key={index}
                room={bundle}
                label={roomWords.seatingOption(index + 1)}
                labels={data.labels}
                hideStatus
                actions={
                  onCombination && (
                    <>
                      <button
                        onClick={() => onCombination('choose', index + 1)}
                        disabled={!!busy}
                        className="rounded-full bg-ink px-3.5 py-1.5 text-sm font-medium text-white transition hover:bg-ink/85 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {roomWords.addAllToCart(newSpendText(bundle.totals))}
                      </button>
                      <button
                        onClick={() => onCombination('dismiss', index + 1)}
                        disabled={!!busy}
                        className="rounded-full px-3 py-1.5 text-sm font-medium text-muted transition hover:text-ink disabled:opacity-50"
                      >
                        {roomWords.notThisOption}
                      </button>
                    </>
                  )
                }
              />
            ))}
            {onCombination && (
              <button
                onClick={() => onCombination('more', null)}
                disabled={!!busy}
                className="w-fit rounded-full border border-clay/30 bg-surface px-3.5 py-1.5 text-sm font-medium text-clay shadow-card transition hover:border-clay hover:bg-clay hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
              >
                {roomWords.moreOptions}
              </button>
            )}
          </div>
        )}

        <RawJson value={data} />
          </>
        )}
      </div>
    </div>
  )
}
