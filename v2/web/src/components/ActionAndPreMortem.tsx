import { useState } from 'react'
import { toast } from 'sonner'
import Markdown from 'react-markdown'
import type { Analysis } from '../api'

export default function ActionAndPreMortem({data}:{data:Analysis}) {
  const decision = data.decision
  const [shift,setShift] = useState(0)
  const [copyError,setCopyError] = useState('')
  if(!decision) return null
  const scenario = decision.what_if
  const projected = scenario.baseline && scenario.growth!=null ? Math.round(scenario.baseline*(1+scenario.growth+shift/100)) : 0
  const brief = decision.action_deck.one_paragraph_brief
  async function copy() {
    try {
      await navigator.clipboard.writeText(brief)
      toast.success('브리프를 복사했습니다.')
    } catch {
      setCopyError('복사에 실패했습니다. 브라우저 권한을 확인해 주세요.')
    }
  }
  return <section className="related action-deck">
    {decision.label && <p role="status">{decision.label}</p>}
    <h2>실행 점검</h2>
    <ol>{decision.action_deck.sharp_questions.map(item=><li key={item}>{item}</li>)}</ol>
    <Markdown>{decision.action_deck.one_paragraph_brief}</Markdown>
    <button onClick={()=>void copy()}>마크다운 복사</button>
    <ul>{decision.action_deck.verify_checklist.map(item=><li key={item}>{item}</li>)}</ul>
    <h3>세 가지 시나리오</h3>
    <div className="bridge">{decision.pre_mortem.map(item=><article key={item.scenario}>
      <b>{item.scenario}</b><p>신호: {item.trigger_signal}</p><p>영향: {item.affected_party}</p>
    </article>)}</div>
    {!!scenario.unit && <><h3>What-If</h3>
      <label>성장률 조정 {shift>0?'+':''}{shift}%p <input type="range" min={-15} max={15} step={.1} value={shift}
        aria-valuetext={`${projected.toLocaleString('ko-KR')} ${scenario.unit}`} onChange={event=>setShift(Number(event.target.value))}/></label>
      <p>{scenario.unit==='%p' ? `사용자 시뮬레이션: 기준 ${((scenario.growth||0)*100).toFixed(1)}% ${shift>=0?'+':''}${shift}%p = ${(((scenario.growth||0)*100)+shift).toFixed(1)}%` : projected>0 && `사용자 시뮬레이션: ${scenario.baseline!.toLocaleString('ko-KR')} × (1+${((scenario.growth||0)*100).toFixed(1)}%${shift>=0?'+':''}${shift}%p) = ${projected.toLocaleString('ko-KR')} ${scenario.unit}. 확정 실적이 아닙니다.`}</p>
    </>}
    {copyError && <p role="alert">{copyError}</p>}
    {!!decision.annual_facts.length && <ul>{decision.annual_facts.map(item=><li key={item}>{item}</li>)}</ul>}
  </section>
}
