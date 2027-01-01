import { useState } from 'react'
import type { Analysis, Viz } from '../../api'
import Chart from './Chart'
import type { Filter } from './VizStage'

export default function KeywordMBA({basket,sources,explore,filter}:{basket:Viz['keyword_basket'];sources:Analysis['sources'];explore:(q:string)=>void;filter:Filter}) {
  const [base,setBase]=useState(0)
  const [sub,setSub]=useState(-1)
  const group=basket[base]
  if(!group) return <p>공동 언급을 계산할 기사 문장이 없습니다.</p>
  const related=group.related_sub
  function pick(i:number) {
    setSub(i)
    const r=related[i]
    filter(sources.flatMap((s,j)=>s.url===r.url || (s.text.includes(r.term) && s.text.includes(group.keyword))?[j+1]:[]))
  }
  const current=related[sub]
  const other=basket.find(x=>x.keyword===current?.term)
  const entry=current ? other ?? {keyword:current.term,wiki_summary:'',wiki_url:'',questions:[
    {role:'회의',q:`${current.term} 관련 근거가 ${group.keyword} 전망을 뒷받침하나요?`},
    {role:'산업',q:`${current.term} 변화로 ${group.keyword} 산업은 어떤 영향을 받나요?`},
    {role:'소비',q:`${current.term} 변화가 소비자 가격이나 선택에 미칠 영향은?`},
  ]} : group
  return <>
    <div className="chart-lead"><h3>함께 등장하는 말</h3><span>가로: 동시 언급 비율 / 세로: 예상 대비 배수</span></div>
    <div className="pivots">{basket.map((item,i)=><button key={item.keyword} aria-pressed={base===i} onClick={()=>{setBase(i);setSub(-1);filter([])}}>{item.keyword}</button>)}</div>
    <div className="bridge">
      <div>
        {related.length?<Chart label="관련어별 동시 언급 비율과 향상도" height={316} select={pick}
          draw={(p,w)=>({
            grid:{top:48,bottom:36,left:48,right:36},
            xAxis:{type:'value',splitNumber:3,axisLabel:{formatter:'{value}%',color:p.sub},splitLine:{lineStyle:{color:p.rule}}},
            yAxis:{type:'value',splitNumber:4,axisLabel:{formatter:'{value}×',color:p.ink},splitLine:{lineStyle:{color:p.rule}}},
            series:[{type:'scatter',labelLayout:{hideOverlap:true},data:related.map((r,i)=>({value:[+(r.support*100).toFixed(2),r.lift],
              symbolSize:Math.min(1,w/600)*(12+28*Math.sqrt(r.support/Math.max(...related.map(t=>t.support)))),
              itemStyle:{color:i===sub?p.signal:p.blue,opacity:.78},
              label:{show:w>=520 || i===sub,position:'top',color:p.ink,formatter:r.term,backgroundColor:p.sheet,padding:[1,3]},
              tooltip:{formatter:()=>`${r.term}  ${(r.support*100).toFixed(1)}%  ${r.lift.toFixed(2)}×`}}))}]
          })}/>:<p>관련어가 함께 등장한 문장이 없습니다.</p>}
        <div className="chart-links">{related.map((r,i)=><button key={r.term} onClick={()=>pick(i)} aria-pressed={sub===i}>{r.term}</button>)}</div>
        <small>배수는 두 단어가 독립적일 때의 예상 비율에 비해 실제로 함께 나온 비율입니다.</small>
      </div>
      <div className="concept">
        <h3>{entry.keyword}</h3>
        {entry.wiki_url && entry.wiki_summary && <p>{entry.wiki_summary} <a href={entry.wiki_url} target="_blank" rel="noreferrer">위키백과 ↗</a></p>}
        {current && <>
          <b>{group.keyword} × {current.term}</b>
          <p>{current.blurb}</p>
          <button className="question" onClick={()=>explore(current.term)}>{current.term} 더 알아보기 →</button>
          <div className="chart-links">{sources.map((s,i)=>s.url && (s.url===current.url || (s.text.includes(current.term) && s.text.includes(group.keyword)))?
            <a key={s.url} href={s.url} target="_blank" rel="noreferrer">[{i+1}] {s.domain} ↗</a>:null)}</div>
        </>}
        {entry.questions.map(({role,q})=><button key={role} className="question" onClick={()=>explore(q)}><span>{role}</span>{q}</button>)}
      </div>
    </div>
  </>
}
