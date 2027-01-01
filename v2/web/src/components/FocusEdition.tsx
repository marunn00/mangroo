import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ArrowRight, History, Presentation, X } from 'lucide-react'
import { annualFigures, compactWon, post, TIMEOUT, type Analysis, type Citation } from '../api'
import JournalTimeline, { type JournalResult } from './JournalTimeline'
import { AnnualResults } from './AdaptiveArtifactCanvas'
import { citationLabel, Inline, matchesSource } from './CitationReader'
import { DissolveSwitch } from './EditorialMotion'
import './FocusEdition.css'

type Props = {
  data: Analysis
  onJournal: (quote:string)=>void
  onCompare: (query:string)=>void
  children: ReactNode
  actions?: ReactNode
}

const lenses = ['종합','산업·영업','리스크 감사','AI 기술'] as const
type Lens = typeof lenses[number]

export function financialCompanies(data:Analysis) {
  if (!data.financial_statements?.length) return annualFigures(data)
  const financial_context = data.financial_statements.map(({corp,years})=>({
    issuer:corp,years:years.map(({year,url,revenue_trillion,op_profit_trillion,yoy_pct})=>({
      year,url,매출액:revenue_trillion==null ? undefined : revenue_trillion*1e12,
      영업이익:op_profit_trillion==null ? undefined : op_profit_trillion*1e12,yoy_pct,
    })),
  }))
  return annualFigures({...data,financial_context})
}

export function FinancialChart({data}:{data:Analysis}) {
  const companies = financialCompanies(data)
  return companies.length ? <AnnualResults companies={companies}/> : null
}

export function useJournal(data:Analysis) {
  const mode = data.mode ?? 'article'
  const input = mode==='claim' ? data.input : data.article.title
  const source_url = mode==='article' ? data.article.url || undefined : undefined
  const key = JSON.stringify([data.id,mode,input,source_url])
  const [response,setResponse] = useState<{key:string;result:JournalResult|null}>()
  const journal = response?.key===key ? response.result : null
  useEffect(()=>{
    if (!input) return
    const request = new AbortController()
    post<JournalResult|null>('journal',{input,mode,source_url},TIMEOUT.network,request.signal).then(result=>{
      if (!request.signal.aborted) setResponse({key,result})
    }).catch(()=>{})
    return ()=>request.abort()
  },[key,mode,input,source_url])
  const financial = !data.financial_statements?.length && !!journal?.financial_statements?.length
  if (!journal || !(journal.timeline.length || journal.related.length || journal.counter.length || financial || journal.roles?.candidates.length)) return {}
  return {
    link:<a className="journal-link" href="#journal-timeline" onClick={event=>{
      const target = document.getElementById('journal-timeline')
      if (!target || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      event.preventDefault()
      target.focus({preventScroll:true})
      target.scrollIntoView({block:'start'})
    }}><History/>저널 연표</a>,
    timeline:<JournalTimeline key={key} journal={journal}>
      {financial && <FinancialChart data={{...data,financial_statements:journal.financial_statements}}/>}
    </JournalTimeline>,
  }
}

function Link({url,children}:{url:string;children:ReactNode}) {
  return /^https?:\/\//i.test(url) ? <a href={url} target="_blank" rel="noreferrer">{children} ↗</a> : <>{children}</>
}

function evidence(data:Analysis) {
  return data.claims.map((claim,index)=>{
    const refs = claim.citations?.filter(r=>matchesSource(r,data.sources)) || []
    const confirmed = claim.verdict==='사실' && refs.some(r=>r.role==='filing' && claim.evidence_indices.includes(r.source_index))
    return {number:index+1,claim,refs,confirmed,indices:[...new Set(refs.map(r=>r.source_index))]}
  })
}
type Row = ReturnType<typeof evidence>[number]

function Quote({data,cite}:{data:Analysis;cite:Citation}) {
  const source = data.sources[cite.source_index-1]
  return <figure className="fe-quote">
    <blockquote>{cite.role==='filing' ? compactWon(cite.quote) : `“${cite.quote}”`}</blockquote>
    <figcaption>{citationLabel[cite.role]} · <Link url={source.url}>[{cite.source_index}] {source.title || source.domain}</Link></figcaption>
  </figure>
}

function EvidenceMap({data,rows,onJournal,onCompare}:Omit<Props,'children'> & {rows:Row[]}) {
  const [index,pick] = useState(0)
  const [source,select] = useState<number>()
  const current = rows[index]
  if (!current) return null
  const {claim,refs,confirmed} = current
  const sources = [...new Set(rows.flatMap(r=>r.indices))].sort((a,b)=>a-b)
  const active = source ?? current.indices[0]
  const quotes = refs.filter(r=>r.source_index===active)
  return <section className="fe-map" aria-label="주장별 인용 지도">
    <div className="fe-line">
      <h2>주장 {rows.length}개와 인용 출처 {sources.length}곳</h2>
      <span>공시로 확인 {rows.filter(r=>r.confirmed).length}건</span>
    </div>
    <p>번호를 눌러 주장과 출처를 대조하세요. 선은 원문과 일치하는 인용을 뜻하며 사실 여부와는 다릅니다.</p>
    <div className="fe-scroll">
      <div style={{minWidth:`${Math.max(rows.length,sources.length)*3}rem`}}>
        <div className="fe-nodes">{rows.map((r,i)=>
          <button key={r.number} aria-pressed={index===i} title={r.claim.text} aria-label={`주장 ${r.number}: ${r.claim.text}`}
            onClick={()=>{pick(i);select(undefined)}}>{String(r.number).padStart(2,'0')}</button>)}</div>
        {sources.length>0 && <>
          <svg className="landscape fe-lines" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
            {rows.flatMap((r,i)=>r.indices.map(n=>{
              const x = (i+.5)*100/rows.length
              const y = (sources.indexOf(n)+.5)*100/sources.length
              return <path key={`${i}-${n}`} d={`M${x} 0 C${x} 56 ${y} 44 ${y} 100`}
                vectorEffect="non-scaling-stroke" className={index===i ? active===n?'chosen':'linked':''}/>
            }))}
          </svg>
          <div className="fe-nodes">{sources.map(n=>
            <button key={n} aria-pressed={n===active} title={data.sources[n-1].title} aria-label={`출처 ${n}: ${data.sources[n-1].title}`}
              onClick={()=>{if (!current.indices.includes(n)) pick(rows.findIndex(r=>r.indices.includes(n)));select(n)}}>[{n}]</button>)}</div>
        </>}
      </div>
    </div>
    <DissolveSwitch activeKey={`${current.number}-${active ?? 0}`} className="fe-pair">
      <div>
        <strong>주장 {current.number}　/　{confirmed?'공시로 확인':'독립 확인 전'}</strong>
        <p className="fe-statement">{compactWon(claim.text)}</p>
        <p>{compactWon(claim.nuance.join(' '))}</p>
        <div className="fe-actions">
          <button onClick={()=>onJournal(claim.text)}>기록하기</button>
          <button onClick={()=>onCompare(claim.text)}>이 주장으로 비교 <ArrowRight/></button>
        </div>
      </div>
      <div>{quotes.map((ref,i)=><Quote key={i} cite={ref} data={data}/>)}</div>
    </DissolveSwitch>
  </section>
}

function Slides({data,rows,lines}:{data:Analysis;rows:Row[];lines:string[]}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [page,set] = useState(0)
  const slides = [
    {label:'기사',title:data.article.title,body:<Link url={data.article.url}>{data.article.sitename || data.article.domain || '원문'}</Link>},
    ...lines.map(line=>({label:'요약',title:line,body:null})),
    ...(data.story?.hero_numbers || []).map(item=>({label:item.label,title:item.value,body:<p>{item.delta_note} <Link url={data.article.url}>기사 원문</Link></p>})),
    ...rows.map(({claim,refs,confirmed})=>({label:confirmed?'공시로 확인':'주장 · 독립 확인 전',title:claim.text,
      body:<>{compactWon(claim.nuance.join(' '))}{refs.map((ref,i)=><Quote key={i} data={data} cite={ref}/>)}</>})),
    ...(data.decision?.action_deck.sharp_questions || []).map(q=>({label:'토론 질문',title:q,body:null}))
  ]
  const slide = slides[page]
  const move = (step:number)=>set(Math.max(0,Math.min(slides.length-1,page+step)))
  return <>
    <button className="fe-show" onClick={()=>{set(0);dialog.current?.showModal()}}><Presentation/>발표</button>
    <dialog ref={dialog} className="fe-slides" aria-label="분석 발표" onKeyDown={e=>{
      if (e.key==='ArrowRight') move(1)
      if (e.key==='ArrowLeft') move(-1)
    }}>
      <div className="fe-line"><strong>{slide.label}</strong><button onClick={()=>dialog.current?.close()}>발표 종료 <X/></button></div>
      <div key={page} className="fe-stage mist-arrive" aria-live="polite">
        <h2><Inline text={slide.title} data={data}/></h2>{slide.body}
      </div>
      <div className="fe-line">
        <button disabled={!page} onClick={()=>move(-1)}><ArrowLeft/>이전</button>
        <span>{page+1} / {slides.length}</span>
        <button disabled={page===slides.length-1} onClick={()=>move(1)}>다음<ArrowRight/></button>
      </div>
      <progress value={page+1} max={slides.length} aria-label="발표 진행률"/>
    </dialog>
  </>
}

export default function FocusEdition(props:Props) {
  return <Edition key={props.data.id} {...props}/>
}

type ReadingView = {redline:boolean;sources:{title:string;url:string;source_index:number}[]}

function ReadBoundary({data}:{data:Analysis}) {
  const [open,setOpen] = useState(false)
  const [view,setView] = useState<ReadingView|null>()
  useEffect(()=>{
    if (!open) return
    const request = new AbortController()
    fetch(`/api/v2/reading/${data.id}?scope=read_only`, {
      cache:'no-store', signal:AbortSignal.any([request.signal,AbortSignal.timeout(TIMEOUT.network)])
    }).then(async response=>{
      if (!response.ok) throw Error()
      const record:ReadingView = await response.json()
      if (!request.signal.aborted) setView(record)
    }).catch(()=>{if (!request.signal.aborted) setView(null)})
    return ()=>request.abort()
  },[data.id,open])
  return <details className="fe fe-more" onToggle={event=>{
    setOpen(event.currentTarget.open)
    if (!event.currentTarget.open) setView(undefined)
  }}>
    <summary>내가 읽은 판본만 보기</summary>
    {view ? <>
      {view.redline && <p>내 주의 목록과 일치하는 표현이 있습니다.</p>}
      {view.sources.length ? view.sources.map(row=><p key={row.source_index}>
        [{row.source_index}] <Link url={row.url}>{row.title}</Link>
      </p>) : <p>이 분석의 출처 중 현재 판본을 읽었다고 기록한 자료가 없습니다.</p>}
    </> : <p role="status">{view===null?'이 기기의 읽기 기록을 확인하지 못했습니다.':'읽기 기록을 확인하고 있습니다.'}</p>}
  </details>
}

function Edition({data,children,onJournal,onCompare,actions}:Props) {
  const journal = useJournal(data)
  const [lens,setLens] = useState<Lens>(()=>lenses.find(name=>name===localStorage.getItem('reader-lens')) ?? '종합')
  const insight = data.lens_insights?.[lens]?.trim()
  const rows = evidence(data)
  const cited = rows.filter(r=>r.indices.length)
  const lines = insight ? [insight,...data.summary.easy] : data.summary.easy
  return <>
    <div className="fe">
      <div className="fe-tools">
        <div className="fe-lenses" role="group" aria-label="분석 관점">
          {lenses.map(name=><button key={name} aria-pressed={lens===name} onClick={()=>{
            setLens(name)
            localStorage.setItem('reader-lens',name)
          }}>{name}</button>)}
        </div>
        {journal.link}
        <Slides key={lens} data={data} lines={lines} rows={rows}/>
        {actions}
      </div>
      <div aria-live="polite">
        <DissolveSwitch activeKey={lens}>
          {insight && <p className="fe-insight">
            <strong>{lens}</strong><Inline text={insight} data={data}/>
          </p>}
        </DissolveSwitch>
      </div>
    </div>
    {children}
    {journal.timeline}
    {!!data.statements?.length && <details className="fe fe-more">
      <summary>화자별 발언 대조</summary>
      {data.statements.map((s,i)=><p key={i}>
        <strong>{s.speaker}</strong> {s.change==='SHIFT'?'입장 변화 후보':'기준 발언 또는 같은 입장'} · “{s.statement_quote}” [{s.source_index}]
      </p>)}
    </details>}
    {data.cams && !data.saved_example && <ReadBoundary data={data}/>}
    {!!cited.length && <details className="fe fe-more">
      <summary>주장별 인용 지도</summary>
      <EvidenceMap data={data} rows={cited} onJournal={onJournal} onCompare={onCompare}/>
    </details>}
  </>
}
