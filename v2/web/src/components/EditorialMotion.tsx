import { useRef, type ReactNode } from 'react'
import { AnimatePresence, motion, useReducedMotion, useScroll, useTransform, type MotionValue } from 'motion/react'
import './EditorialMotion.css'

// Matches --dissolve (380ms) and --unfold (467ms) in paper.css so JS and CSS motion stay synchronized.
const MIST_EASE = [0.22, 0.61, 0.36, 1] as const
const DISSOLVE_OUT_S = 0.16
const DISSOLVE_IN_S = 0.34

/**
 * Smooth dissolve-out and materialize-in switch ("스스스 사라지다가 생성되는" 전환).
 * Rests strictly at opacity 1 and filter none so typography stays sharp and WCAG-compliant.
 */
export function DissolveSwitch({
  activeKey,
  className,
  children,
}: {
  activeKey: string | number
  className?: string
  children: ReactNode
}) {
  const reduced = useReducedMotion()
  if (reduced) return <div className={className}>{children}</div>
  return <AnimatePresence mode="wait" initial={false}>
    <motion.div
      key={activeKey}
      className={`dissolve-stage ${className || ''}`}
      initial={{ opacity: 0, y: 8, filter: 'blur(5px)' }}
      animate={{ opacity: 1, y: 0, filter: 'blur(0px)', transition: { duration: DISSOLVE_IN_S, ease: MIST_EASE } }}
      exit={{ opacity: 0, y: -6, filter: 'blur(4px)', transition: { duration: DISSOLVE_OUT_S, ease: MIST_EASE } }}
    >
      {children}
    </motion.div>
  </AnimatePresence>
}

export type Phrase = { text: string; emphasis?: boolean; underline?: boolean }

function LitPhrase({
  phrase,
  index,
  total,
  progress,
}: {
  phrase: Phrase
  index: number
  total: number
  progress: MotionValue<number>
}) {
  const start = (index / total) * 0.72
  const end = Math.min(1, start + 0.34)
  const lit = useTransform(progress, [start, end], [0, 1])
  const sweep = useTransform(progress, [start, end], ['0%', '100%'])

  return <motion.span
    className={`lit-phrase${phrase.emphasis ? ' is-emphasis' : ''}${phrase.underline ? ' is-underlined' : ''}`}
    style={{
      '--lit': lit,
      '--sweep': sweep,
    } as Record<string, unknown>}
  >
    {phrase.text}
  </motion.span>
}

/**
 * Scroll-illuminated editorial statement inspired by Aonnoy's manifesto light-up.
 * Unlit phrases keep AA-safe --dim-ink (>=5.6:1) at opacity 1 and illuminate to full --ink with a signal sweep.
 */
export function IlluminateStatement({
  kicker,
  phrases,
  footer,
  className,
}: {
  kicker?: string
  phrases: Phrase[]
  footer?: ReactNode
  className?: string
}) {
  const reduced = useReducedMotion()
  const ref = useRef<HTMLElement>(null)
  const { scrollYProgress } = useScroll({
    target: ref,
    offset: ['start 0.9', 'end 0.42'],
  })

  return <section ref={ref} className={`illuminate-section ${className || ''}`} aria-label={kicker || '편집 선언'}>
    {kicker && <span className="mono-kicker">{kicker}</span>}
    <p className="illuminate-copy">
      {reduced
        ? phrases.map((phrase, index) => (
          <span key={index} className={`lit-phrase is-full${phrase.emphasis ? ' is-emphasis' : ''}${phrase.underline ? ' is-underlined' : ''}`}>
            {phrase.text}
          </span>
        ))
        : phrases.map((phrase, index) => (
          <LitPhrase key={index} phrase={phrase} index={index} total={phrases.length} progress={scrollYProgress}/>
        ))}
    </p>
    {footer && <div className="illuminate-footer">{footer}</div>}
  </section>
}

/**
 * Santal-inspired architectural cover frame with hairline grid guides and corner registration marks.
 */
export function CoverFrame({
  className,
  label,
  children,
}: {
  className?: string
  label?: string
  children: ReactNode
}) {
  return <div className={`cover-frame ${className || ''}`}>
    <span className="cover-mark is-tl" aria-hidden="true">+</span>
    <span className="cover-mark is-tr" aria-hidden="true">{label || '+'}</span>
    {children}
  </div>
}
