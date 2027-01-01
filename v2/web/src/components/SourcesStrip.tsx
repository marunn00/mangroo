import { ArrowUpRight, Check } from 'lucide-react'
import type {Progress} from '../api'

export default function SourcesStrip({progress:p}:{progress:Progress}) {
  return <section className="strip" aria-label="분석에 사용한 출처">
    <div className="stages" role="status">
      {['원문','출처 대조','요약','판정'].map((label,i)=>{
        const n = p.id?4:p.summary?3:p.sources?2:0
        return <span key={label} className={i<n?'complete':''}>{i<n?<Check/>:i+1} {label}</span>
      })}
      <strong>{p.offline?'저장본':p.stage || `출처 ${p.sources?.length}건`}</strong>
    </div>
    <div className="rail">
      {p.sources ? p.sources.slice(0,6).map((s,i)=>
        <a key={s.url} className="source" href={s.url || '#article'} target={s.url?'_blank':undefined} rel="noreferrer">
          <small><b>[{i+1}]</b><strong>{s.domain}</strong>{s.tier}<ArrowUpRight/></small>
          <span>{s.title}</span>
          <time>{s.published_at?.slice(0,10) || '날짜 미상'} {s.kind==='wiki'?'수정':''}</time>
        </a>) : Array.from({length:6},(_,i)=><div className="source waiting" key={i}><i/><i/><i/></div>)}
    </div>
  </section>
}
