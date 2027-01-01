import { useState, type ReactNode } from 'react'
import { ArrowUpRight } from 'lucide-react'
import { compactWon, type Analysis, type Counter } from '../api'
import './JournalTimeline.css'

type Source = {day:string;provider:string;title:string;url:string;excerpt:string;correction?:boolean}
type Row = Source & {rank:number}
const roleLabels = {PINPOINT:'비교 공시',ANCHOR:'관련 사건',BRIDGE:'연결 요인',COUNTERWEIGHT:'반대 근거·제약'}
type Role = keyof typeof roleLabels
type Candidate = Source & {id:number;role:Role;reason:string;excerpt_sha256:string}
export type JournalResult = {
  total:number; timeline:Row[]; related:Row[]; rank_ms:number; retrieval_ms:number
  generation?:number; period?:{start:string;end:string}
  roles?:{candidates:Candidate[];missing:Role[]}|null
  counter:(Row & Pick<Counter,'attack_type'|'quote'> & {claim:string})[]
  financial_statements?:Analysis['financial_statements']
}

const angles = {ATTACK:'사실관계',UNDERCUT:'전제',AMENDS:'시점 변화',OPINION:'해석'}

function SourceLink({row}:{row:Source}) {
  return <a href={row.url} rel="noreferrer" target="_blank">
    <small><time dateTime={row.day}>{row.day}</time>{row.provider}{row.correction && <b>정정 관련</b>}</small>
    {compactWon(row.title)} <ArrowUpRight aria-hidden="true"/>
  </a>
}

const previewLength = 180

function preview(row:Row) {
  if (!row.excerpt || row.excerpt===row.title) return ''
  const body = row.excerpt.trim()
    .replace(/^.*?기자\s*입력\s*:?\s*\d{4}\.\d{2}\.\d{2}\s+\d{2}:\d{2}(?::\d{2})?\s*/su,'')
  const excerpt = compactWon(body.startsWith(row.title) ? body.slice(row.title.length).trim() : body)
  const endings = [...excerpt.matchAll(/[.!?。！？]["'”’」』)]*(?=\s|$)/gu)]
  const end = endings.findLast(match=>match.index+match[0].length<=previewLength)
  const sentences = end ? excerpt.slice(0,end.index+end[0].length) : ''
  return /##|기자\s*입력/.test(sentences) ? '' : sentences
}

function Milestones({rows,period}:{rows:Row[];period:JournalResult['period']}) {
  const ranked = rows.toSorted((a,b)=>b.rank-a.rank)
  const [selected,select] = useState(ranked[0])
  const [byRank,sort] = useState(false)
  const ordered = byRank ? ranked : rows
  const [today] = useState(()=>new Date())
  const year = today.getFullYear()
  const first = Number((period?.start ?? rows[0].day).slice(0,4))
  const last = Number((period?.end ?? rows[rows.length-1].day).slice(0,4))
  const span = last-first+1
  const ticks = span===1 ? [first] : span<5 ? [first,last] : [first,Math.floor((first+last)/2),last]
  const elapsed = (today.getTime()-Number(new Date(year,0,1)))/(Number(new Date(year+1,0,1))-Number(new Date(year,0,1)))
  const todayPosition = `${(year-first+elapsed)/span*100}%`
  const excerpt = preview(selected)
  return <section className="journal-events">
    <h3>연도별 주요 기록</h3>
    <figure className="journal-plot">
      <figcaption>상대 관련도 · 가장 높은 기록을 100으로 표시합니다. 빈 해는 검색 결과가 없습니다.</figcaption>
      <div className="journal-bars" style={{gridTemplateColumns:`repeat(${span},minmax(0,1fr))`}}>
        {rows.map(row=>{
          const date = Number(row.day.slice(0,4))
          const score = ranked[0].rank ? row.rank/ranked[0].rank*100 : 0
          const label = `${date}년 상대 관련도 ${score.toFixed(1)}`
          return <button key={row.day} style={{gridColumn:date-first+1}} aria-pressed={selected===row}
            title={label} aria-label={label} aria-controls="journal-milestone" onClick={()=>select(row)}>
            <span style={{height:`${score}%`}}/>
          </button>
        })}
        {year===last && <time style={{left:todayPosition}}>오늘 {year}.{today.getMonth()+1}.{today.getDate()}</time>}
      </div>
      <div className="journal-scale" aria-hidden="true">
        {ticks.map(tick=><span key={tick} style={{left:`${(tick-first+.5)/span*100}%`}}>{tick}</span>)}
      </div>
    </figure>
    <header>
      <strong>기록 선택</strong>
      {rows.length>1 && <div role="group" aria-label="주요 기록 정렬">
        <button aria-pressed={!byRank} onClick={()=>sort(false)}>연도순</button>
        <button aria-pressed={byRank} onClick={()=>sort(true)}>관련도순</button>
      </div>}
    </header>
    <ol className="journal-years" aria-label="기록 연도 선택">
      {ordered.map(row=><li key={row.day}>
        <button aria-pressed={row===selected} onClick={()=>select(row)} aria-controls="journal-milestone">
          {row.day.slice(0,4)}년
        </button>
      </li>)}
    </ol>
    <div id="journal-milestone" aria-live="polite">
      <article key={selected.day}>
        <strong>주요 기록 중 관련도 {ranked.indexOf(selected)+1}위</strong>
        <SourceLink row={selected}/>
        {excerpt && <p>{excerpt}</p>}
      </article>
    </div>
  </section>
}

export default function JournalTimeline({journal,children}:{journal:JournalResult;children:ReactNode}) {
  const {timeline,related,counter,period,roles} = journal
  return <section id="journal-timeline" aria-labelledby="journal-title" tabIndex={-1}>
    <header>
      <h2 id="journal-title">저널 연표</h2>
      {period && <small>공개 기록 {journal.total.toLocaleString('ko-KR')}건 · {period.start} ~ {period.end}</small>}
      {!!timeline.length && <small>기록이 있는 {timeline.length}개 연도에서 한 건씩 골랐습니다.</small>}
    </header>
    {!!(timeline.length || related.length) && <div className="journal-grid">
      {!!timeline.length && <Milestones rows={timeline} period={period}/>}
      {!!related.length && <section className="journal-recent">
        <h3>관련 자료</h3>
        <ul>{related.toSorted((a,b)=>b.day.localeCompare(a.day)).map(row=>
          <li key={row.url+row.day}><SourceLink row={row}/></li>)}</ul>
      </section>}
    </div>}
    {roles===null && <p className="excerpt-note">역할별 대조 자료를 불러오지 못해 기본 검색 결과만 표시합니다.</p>}
    {roles && <section className="journal-claims">
      <h3>역할별 비교 자료</h3>
      <p>선정 이유와 출처를 확인하세요. 같은 발표를 옮긴 보도나 과거 공시만으로 현재 주장을 검증할 수는 없습니다.</p>
      {roles.candidates.map(row=><details key={row.role}>
        <summary><b>{roleLabels[row.role]}</b>{row.title}</summary>
        <p>{row.reason}</p>
        <SourceLink row={row}/>
      </details>)}
      {!!roles.missing.length && <p>이 색인에서 찾지 못한 자료: {roles.missing.map(role=>roleLabels[role]).join(', ')}</p>}
    </section>}
    {!!counter.length && <section className="journal-claims">
      <h3>대조할 과거 주장</h3>
      <p>당시의 전제와 표현을 비교해 보세요. 이 기록만으로 지금 주장의 사실 여부를 판단할 수 없습니다.</p>
      {counter.map(row=><details key={row.url+row.claim+row.attack_type}>
        <summary><b>{angles[row.attack_type]}</b>{compactWon(row.claim)}</summary>
        <blockquote cite={row.url}>{compactWon(row.quote)}</blockquote>
        <SourceLink row={row}/>
      </details>)}
    </section>}
    {children}
  </section>
}
