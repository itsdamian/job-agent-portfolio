import type { CSSProperties } from 'react'
import type { Job } from '../api/types'
import { useSwipe, type SwipeKind } from '../hooks/useSwipe'
import { Highlights } from './Highlights'

const STAMP_LABEL: Record<SwipeKind, string> = { go: '候選', skip: '略過', later: '稍後看' }

/** Where a card goes when it leaves, in the card's own size: a swipe, a button and a key all use it. */
const EXIT: Record<SwipeKind, string> = {
  go: 'translate(130%, 0) rotate(18deg)',
  skip: 'translate(-130%, 0) rotate(-18deg)',
  later: 'translate(0, -130%)',
}

interface Props {
  job: Job
  /** The way the card is leaving right now, if it is. */
  leaving: SwipeKind | null
  /** Just arrived from under the pile: plays the short rise-in. */
  entering?: boolean
  /** Moved by a failed save: a short shake. */
  shaking?: boolean
  reducedMotion: boolean
  /** A drag went far enough: the page should treat it like any other action. */
  onCommit: (kind: SwipeKind) => void
}

export function SwipeCard({ job, leaving, entering, shaking, reducedMotion, onCommit }: Props) {
  const { state, handlers } = useSwipe({ onCommit, disabled: leaving !== null })

  let transform: string | undefined
  let opacity: number | undefined
  if (leaving) {
    transform = reducedMotion ? undefined : EXIT[leaving]
    opacity = 0
  } else if (state.dragging && !reducedMotion) {
    transform = `translate(${state.dx}px, ${state.dy}px) rotate(${state.dx / 18}deg)`
  } else if (state.dragging) {
    // Reduced motion: the card stays put and fades as it is dragged.
    opacity = 1 - Math.min(state.intent.progress, 1) * 0.5
  }
  const style: CSSProperties = { transform, opacity }

  const stampOpacity = (kind: SwipeKind): number => {
    if (leaving === kind) return 1
    return state.intent.kind === kind ? Math.min(state.intent.progress, 1) : 0
  }

  const classes = [
    'dk-pass',
    state.dragging ? 'dk-dragging' : '',
    leaving ? 'dk-leaving' : '',
    entering ? 'dk-enter' : '',
    shaking ? 'dk-shake' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <article
      className={classes}
      style={style}
      aria-label={`${job.company} ${job.title}${job.screening ? `，分數 ${job.screening.score}` : ''}`}
      tabIndex={0}
      {...handlers}
    >
      <Highlights job={job} />
      {(['go', 'skip', 'later'] as const).map((kind) => (
        <div
          key={kind}
          className={`dk-stamp dk-stamp-${kind}`}
          style={{ opacity: stampOpacity(kind) }}
          aria-hidden="true"
        >
          {STAMP_LABEL[kind]}
        </div>
      ))}
    </article>
  )
}
