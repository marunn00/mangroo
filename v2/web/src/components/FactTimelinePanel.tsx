import { Flag, ArrowUpRight } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { TIMEOUT, post, type Analysis, type Claim } from '../api'
import { Cite } from './CitationReader'

const labels:Record<string,string> = {forecast:'전망',benchmark:'성능 지표',primary:'발표 수치'}

function Fact({claim:c,data:d,number,selected,filter}:{claim:Claim;data:Analysis;number:number;selected:boolean;filter:number[]}) {
  const [sent,setSent] = useState(false)
  async function dispute() {
    setSent(true)
    const save = post<{id:string}>('feedback',{id:d.id,claim:c.text,request_id:crypto.randomUUID()})
    const notice = toast('이의를 접수하고 있습니다.',{duration:TIMEOUT.undo, action:{label:'실행 취소',onClick:async()=>{
      const saved=await save.catch(()=>null)
      if(!saved) return
      try {
        await post('feedback',{undo:saved.id})
        setSent(false)
        toast('이의 제기를 취소했습니다.')
      } catch {toast.error('취소되지 않았습니다. 서버 연결 또는 취소 시간을 확인해 주세요.')}
    }}})
    try { await save } catch {
      toast.dismiss(notice)
      setSent(false)
      toast.error('저장하지 못했습니다. 서버 연결을 확인해 주세요.')
    }
  }
  return <section className="claim fact" data-highlight={selected} data-verdict={c.verdict} hidden={filter.length>0 && !c.evidence_indices.some(index=>filter.includes(index))}>
    <div className="factline">
      <strong>{c.verdict}</strong>주장 {number} / {labels[c.category]}
      <button onClick={dispute} disabled={sent}><Flag/>{sent?'접수됨':'이의 제기'}</button>
    </div>
    <h3>{c.text}</h3>
    {c.nuance.map((s,i)=><p key={i}>{s}</p>)}
    <div className="proof">
      원문 <Cite s={d.article} label="[1]"/>
      {c.evidence_indices.length?'대조 자료':'독립 근거 부족'}
      {c.evidence_indices.map(i=><Cite key={i} s={d.sources[i-1]} label={`[${i}]`}/>)}
    </div>
  </section>
}

export default function FactTimelinePanel({data:d,selected,filter}:{data:Analysis;selected:number[];filter:number[]}) {
  const other = d.counter_perspective
  return <aside className="panel">
    <div className="rubric"><h2>주장 검토</h2><small>AI 초안</small></div>
    {d.claims.length?d.claims.map((c,i)=><Fact key={c.text} data={d} claim={c} number={i+1} selected={selected.includes(i+1)} filter={filter}/>):<p>검토할 수치 주장을 찾지 못했습니다.</p>}
    <section className="chronology">
      <h2>시간순으로 읽기</h2>
      {!d.timeline.length && <p>날짜가 명시된 자료가 없습니다.</p>}
      {d.timeline.map(t=><div key={t.url}>
        <time>{t.date.replaceAll('-','.')} {t.kind==='wiki'?'위키 수정':t.kind==='dart'?'공시':'보도'}</time>
        <a href={t.url} target="_blank" rel="noreferrer">{t.title} <ArrowUpRight/></a>
      </div>)}
    </section>
    <section className="counter">
      <h2>다른 시선</h2>
      {other?<><h3><a href={other.url} target="_blank" rel="noreferrer">{other.title} <ArrowUpRight/></a></h3>
        {other.lines.map(line=><p key={line}>{line}</p>)}</>:<p>별도 출처에서 반론을 확인하지 못했습니다.</p>}
    </section>
  </aside>
}
