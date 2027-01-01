import { ArrowUpRight, ChartColumn, Scale } from 'lucide-react'
import { compactWon, type Analysis, type Argument, type Counter } from '../api'
import { FinancialChart, useJournal } from './FocusEdition'
import StormDialog from './StormDialog'
import { ScaleHandPlate } from './SketchPlates'
import './ClaimEdition.css'

const types = {ATTACK:'사실 모순',UNDERCUT:'전제 훼손',AMENDS:'시점 변화',OPINION:'해석 대립'}

function Evidence({row,data}:{row:Argument|Counter;data:Analysis}) {
  const source = data.sources.find(s=>s.url===row.source_url)!
  const kind = 'attack_type' in row ? row.attack_type : null
  const publisher = source.kind==='dart'?'OpenDART':source.sitename || source.domain
  return <article className="argument mist-arrive">
    <div>
      {kind && <b data-attack={kind}>{kind} <span>{types[kind]}</span></b>}
      <a href={source.url} target="_blank" rel="noreferrer" title={source.title}>
        {source.highlights_only ? <strong>검색 발췌</strong> : <strong>{source.tier}</strong>}{publisher}<ArrowUpRight/>
      </a>
    </div>
    <p>{compactWon(row.point)}</p>
    {source.kind==='dart' && data.financial_statements?.length
      ? <a href="#filings"><ChartColumn/> {source.title} · 연도별 수치 비교</a>
      : <blockquote cite={source.url}>{compactWon(row.quote)}</blockquote>}
  </article>
}

export default function ClaimEdition({data,offline}:{data:Analysis;offline:boolean}) {
  const journal = useJournal(data)
  const audit=data.claim_audit
  const support=audit?.steelman_balance.support ?? []
  const counter=audit?.counter_arguments ?? []
  const financial=!!data.financial_statements?.length
  return <div className="hearing">
    <div className="hearing-tools">
      <h1><Scale/> 내 주장 논리 심문</h1>
      {offline && <small>저장 사례 · 실시간 판정 아님</small>}
      {journal.link}
      {financial && <a href="#filings"><ChartColumn/> 공시 차트</a>}
      {data.sources.some(s=>s.url) && <StormDialog data={data} offline={offline} debate/>}
    </div>
    <div className="revision">
      <section><h2>내 원주장</h2><p>{compactWon(data.input)}</p></section>
      {audit?.refined_claim ? <section><h2>논리 보완 주장</h2><p>{compactWon(audit.refined_claim)}</p></section> : (
        <figure className="plate-frame hearing-plate"><ScaleHandPlate/><figcaption>Fig. 03 — 논리 심문 도판</figcaption></figure>
      )}
    </div>
    {audit?.refined_claim && <div className="hearing-banner">
      <figure className="plate-frame hearing-plate">
        <ScaleHandPlate/>
        <div className="hearing-plate-meta">
          <strong>심문 구조 도면</strong>
          <span>숨은 전제 {audit.hidden_premises.length}건 · 살리는 근거 {support.length}건 · 대조 반론 {counter.length}건</span>
        </div>
        <figcaption>Fig. 03 — 논리 심문 · 전제와 반증 대조</figcaption>
      </figure>
    </div>}
    {!!audit?.hidden_premises.length && <section className="premises">
      <h2>숨은 전제 <span>UNDERCUT</span></h2>
      {audit.hidden_premises.map(({premise,omission})=>
        <div key={premise}><b>{compactWon(premise)}</b><p>{compactWon(omission)}</p></div>)}
    </section>}
    {!!(support.length || counter.length) && <div className="balance">
      {!!(support.length || financial) && <section>{!!support.length && <h2>내 주장을 살리는 근거</h2>}
        {support.map(row=><Evidence key={row.source_url+row.point} row={row} data={data}/>)}
        {financial && <div id="filings"><FinancialChart data={data}/></div>}
      </section>}
      {!!counter.length && <section><h2>내 주장과 대조할 반론</h2>
        {counter.some(row=>data.sources.some(s=>s.url===row.source_url && s.highlights_only)) &&
          <p className="excerpt-note">검색 발췌는 원문 전체를 대조하지 않아 독립적인 반증으로 볼 수 없습니다.</p>}
        {counter.map(row=><Evidence key={row.attack_type+row.source_url+row.point} row={row} data={data}/>)}
      </section>}
    </div>}
    {!counter.length && <p role="status">인용으로 뒷받침할 반증이 부족해 판단을 보류했습니다. 주장에 대상과 기간을 넣어 다시 심문해 보세요.</p>}
    {financial && !support.length && !counter.length && <div id="filings"><FinancialChart data={data}/></div>}
    {journal.timeline}
  </div>
}
