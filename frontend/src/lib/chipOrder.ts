import type { ReplyChoice } from '../api/types'

/** The chip the server sent filled (`highlight`) stays first, whatever the
 *  console groups ahead of it; the rest keep their order. */
export function filledFirst(replies: ReplyChoice[]): ReplyChoice[] {
  return [...replies.filter((r) => r.highlight), ...replies.filter((r) => !r.highlight)]
}
