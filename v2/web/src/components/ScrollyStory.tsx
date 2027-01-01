import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import scrollama from 'scrollama'
import { motion, useReducedMotion } from 'motion/react'
import type { Analysis } from '../api'
import { Inline } from './CitationReader'
import AdaptiveArtifactCanvas, { chartViews } from './AdaptiveArtifactCanvas'
import FactTimelinePanel from './FactTimelinePanel'
import type { Filter } from './viz/VizStage'

const canvasSpring = {type:'spring',stiffness:420,damping:34} as const
const readingLine = .55

function useWide() {
  const [wide,setWide] = useState(() => matchMedia('(min-width:960px)').matches)
  useEffect(() => {
    const query = matchMedia('(min-width:960px)')
    const apply = () => setWide(query.matches)
    query.addEventListener('change', apply)
    return () => query.removeEventListener('change', apply)
  }, [])
  return wide
}

type StoryProps = {data:Analysis; filter:Filter; picked:number[]; selected:number[]; explore:(query:string)=>void}

export default function ScrollyStory(props:StoryProps) {
  return <StoryReader key={props.data.id} {...props}/>
}

function StoryReader({data, filter, picked, selected, explore}:StoryProps) {
  const {beats,extra} = chartViews(data)
  const [index,setIndex] = useState(0)
  const [override,setOverride] = useState(()=>beats.length ? '' : extra[0]?.[0] || '')
  const story = useRef<HTMLElement>(null)
  const jump = useRef(false)
  const wide = useWide()
  const reduce = useReducedMotion()
  const active = beats[index] || beats[0]
  useLayoutEffect(() => {
    const bar = document.querySelector('.reader-bar')
    if (!bar || !story.current) return
    const size = () => story.current?.style.setProperty('--story-top', `${bar.getBoundingClientRect().height}px`)
    const observer = new ResizeObserver(size)
    size()
    observer.observe(bar)
    return () => observer.disconnect()
  }, [data.id])
  useLayoutEffect(() => {
    if (!jump.current) return
    jump.current = false
    story.current?.querySelector(override ? '.story-tool' : `[data-beat="${active.step}"]`)?.scrollIntoView({block:'start'})
  })
  useEffect(() => {
    if (!beats.length || override) return
    const scroller = scrollama()
    scroller.setup({step:'#story [data-beat]', offset:readingLine}).onStepEnter(row => setIndex(row.index))
    const redraw = () => scroller.resize()
    window.addEventListener('resize', redraw)
    return () => { window.removeEventListener('resize', redraw); scroller.destroy() }
  }, [beats.length, data.id, override, wide])
  if (!active && !override) return null
  function go(next:number) {
    if (next===index && !override) {
      story.current?.querySelector(`[data-beat="${active.step}"]`)?.scrollIntoView({block:'start'})
      return
    }
    jump.current = true
    setIndex(next)
    setOverride('')
  }
  const canvas = (view:string) => <AdaptiveArtifactCanvas key={data.id+view} data={data} view={view} filter={filter} explore={explore}/>
  return <section id="story" ref={story} className="scrolly" data-scrolly aria-label="도표로 읽기">
    <div className="mini">
      {active && <nav aria-label="스토리 이동" onKeyDown={event => {
        const buttons = Array.from(event.currentTarget.querySelectorAll('button'))
        const current = buttons.indexOf(event.target as HTMLButtonElement)
        const next = {ArrowRight:(current+1)%beats.length, ArrowLeft:(current+beats.length-1)%beats.length, Home:0, End:beats.length-1}[event.key]
        if (next==null) return
        event.preventDefault()
        buttons[next].focus({preventScroll:true})
        go(next)
      }}>
        {beats.map((beat, i) => <button key={beat.step} aria-current={!override && index===i ? 'step' : undefined}
          onClick={() => go(i)}><span>{beat.step}</span> {beat.kicker}</button>)}
      </nav>}
      {!!extra.length && <select aria-label="도표 보기 선택" value={override} onChange={event => {
        jump.current = true
        setOverride(event.target.value)
      }}>
        {active && <option value="">다른 보기</option>}
        {extra.map(([key,label]) => <option key={key} value={key}>{label}</option>)}
      </select>}
    </div>
    {override ? <div className="story-tool">
      {active && <button onClick={() => go(index)}>← {active.step} {active.kicker} 다시 보기</button>}
      {canvas(override)}
    </div> : <div className="scrolly-grid">
      <div>
        {beats.map(beat => <article key={beat.step} className="beat" data-beat={beat.step} data-active={beat.step===active.step}>
          {!wide && <div className="beat-inline">{canvas(beat.chart_view)}</div>}
          <div className="story-copy">
            <small>{beat.step} {beat.kicker}</small>
            <h2>{beat.title}</h2>
            <p><Inline text={beat.body} data={data}/></p>
            {beat.highlight_key && <mark>{beat.highlight_key}</mark>}
          </div>
          {beat.step==='02' && <FactTimelinePanel data={data} selected={selected} filter={picked}/>}
        </article>)}
      </div>
      {wide && <motion.div className="canvas-sticky" key={active.step}
        initial={reduce ? false : {opacity:.65,y:12}} animate={{opacity:1,y:0}}
        transition={canvasSpring}>{canvas(active.chart_view)}</motion.div>}
    </div>}
  </section>
}
