import { useEffect, useRef, useState } from 'react'
import { stream, TIMEOUT, type Analysis, type Turn } from '../api'
import { Inline } from './CitationReader'

export default function FollowupThread({data,offline}:{data:Analysis;offline:boolean}) {
  const [history,setHistory]=useState<Turn[]>([])
  const [question,setQuestion]=useState('')
  const [pending,setPending]=useState<Turn>()
  const [error,setError]=useState('')
  const active=useRef<AbortController|null>(null)
  useEffect(()=>()=>active.current?.abort(),[])
  async function ask() {
    const q=question.trim()
    if(!q || pending) return
    const request=new AbortController()
    active.current=request
    const signal=AbortSignal.any([request.signal,AbortSignal.timeout(TIMEOUT.followup)])
    setError('')
    setPending({question:q,answer:'',mode:'pending'})
    try {
      if(offline) throw Error()
      const reply=await stream<Pick<Turn,'answer'|'mode'>>('followup',{id:data.id,question:q,history},signal,part=>{
        if(!signal.aborted && part.token) setPending(t=>t && {...t,answer:t.answer+part.token})
      })
      if(signal.aborted) return
      setHistory(old=>[...old,{question:q,...reply}])
      setQuestion('')
    } catch {
      if(request.signal.aborted) return
      const terms=q.split(/\s+/).filter(s=>s.length>1)
      const hits=data.sources.flatMap((s,i)=>{
        const line=s.text.split('\n').find(l=>terms.some(t=>l.includes(t)))
        return line?[`${line.slice(0,260)} [${i+1}]`]:[]
      })
      if(hits.length) {
        setHistory(old=>[...old,{question:q,answer:hits.slice(0,3).join('\n'),mode:'extractive'}])
        setQuestion('')
      } else setError('연결되지 않았고 저장 자료에서 관련 구절을 찾지 못했습니다.')
    } finally {
      if(request===active.current) setPending(undefined)
    }
  }
  return <section className="thread">
    <h2>이 기사에 이어 묻기</h2>
    {!history.length && !pending && <div className="suggestions">{data.decision?.action_deck.sharp_questions.map(q=>
      <button key={q} onClick={()=>setQuestion(q)}>{q}</button>)}</div>}
    {[...history,...(pending?[pending]:[])].map((t,i)=><div key={i}>
      <h3>{t.question}</h3>
      <small>{t.mode==='extractive'?'자료 발췌 / 모델 답변 아님':t.mode==='pending'?'출처 대조 중':'Gemini 답변'}</small>
      <p><Inline data={data} text={t.answer.replace(/\[(\d+(?:,\s*\d+)+)\]/g,(_,ns:string)=>ns.split(',').map(n=>`[${n.trim()}]`).join(''))}/></p>
    </div>)}
    {error && <p role="alert">{error}</p>}
    <form onSubmit={e=>{e.preventDefault();void ask()}}>
      <input aria-label="후속 질문" placeholder="이 수치의 근거는 무엇인가요?" value={question} onChange={e=>setQuestion(e.target.value)} disabled={!!pending} maxLength={4000}/>
      {pending?<button type="button" onClick={()=>active.current?.abort()}>중지</button>:<button disabled={!question.trim()}>질문</button>}
    </form>
  </section>
}
