import { useState } from 'react'
import type { Viz } from '../../api'
import Chart from './Chart'

export default function SourceAuditBoard({audit,highlight,filter,clear}:{audit:Viz['source_audit'];highlight:(refs:number[])=>void;filter:number[];clear:()=>void}) {
  const [query,setQuery]=useState('')
  const [kpiFilter,setKpi]=useState<'all'|'independent'|'linked'|'removed'>('all')
  const {kpi,rows,buckets,deduped_outlets}=audit
  const filtered=rows.map((r,i)=>({...r,i})).filter(r=>{
    const text=[r.reporter_or_org,r.media,r.title].join(' ').toLowerCase()
    const kpiMatch=kpiFilter==='all'||(kpiFilter==='independent'&&r.other_outlet)||(kpiFilter==='linked'&&r.i>0&&r.claim_refs.length>0)
    return kpiMatch&&(!filter.length||filter.includes(r.i+1))&&text.includes(query.trim().toLowerCase())
  })
  return <details className="audit-board" id="audit" data-audit>
    <summary>출처 점검</summary>
    <div className="kpi-filters" role="group" aria-label="출처 지표">
      <button aria-pressed={kpiFilter==='all'} onClick={()=>setKpi('all')}>검토 자료 {kpi.total}</button>
      <button aria-pressed={kpiFilter==='independent'} onClick={()=>setKpi('independent')}>다른 매체 {kpi.independent}</button>
      <button aria-pressed={kpiFilter==='removed'} onClick={()=>setKpi('removed')}>제외 {kpi.deduped}</button>
      <button aria-pressed={kpiFilter==='linked'} onClick={()=>setKpi('linked')}>판정 연결 {Math.round(kpi.verified_ratio*100)}%</button>
    </div>
    <small>판정률은 별도 근거로 사실 여부를 판단할 수 있었던 주장의 비율입니다.</small>
    <Chart label="자료 등급별 건수와 중복 제외 수" height={190} draw={p=>({
      grid:{left:96,right:32,top:12,bottom:12},
      yAxis:{type:'category',inverse:true,data:buckets.map(b=>b.label),axisTick:{show:false},axisLabel:{color:p.ink},axisLine:{show:false}},
      xAxis:{type:'value',minInterval:1,show:false},
      series:[{type:'bar',barWidth:14,showBackground:true,backgroundStyle:{color:p.rule},
        label:{show:true,position:'right',color:p.ink,fontWeight:700},
        data:buckets.map(b=>({value:b.count,itemStyle:{color:b.tone==='confirmed'?p.green:b.tone==='analysis'?p.blue:b.tone==='neutral'?p.sub:p.signal}}))}]
    })}/>
    {deduped_outlets.length>0 && <small>제외 매체: {deduped_outlets.join(', ')}</small>}
    <p><small>원문에는 검토한 주장 번호를, 다른 자료에는 판정 근거로 쓴 번호만 표시합니다. 비교 보도는 독립 검증이 아닙니다.</small></p>
    <input type="search" aria-label="기자·매체 검색" placeholder="기자, 매체, 제목으로 찾기" value={query} onChange={e=>{setQuery(e.target.value);highlight([])}}/>
    {filter.length>0 && <button onClick={clear}>차트 선택 {filter.length}건 / 전체 보기</button>}
    <table onMouseLeave={()=>highlight([])}>
      <thead><tr><th>자료</th><th>기자 / 매체와 제목</th><th>구분</th></tr></thead>
      <tbody>{filtered.map(r=><tr key={r.i} onMouseEnter={()=>highlight(r.claim_refs)}
          onFocus={()=>highlight(r.claim_refs)} onBlur={()=>highlight([])}>
        <td>[{r.i+1}]<br/>{r.tier}</td>
        <td><a href={r.url || '#article'} target={r.url?'_blank':undefined} rel="noreferrer">
          <small>{r.byline_type!=='매체' && `${r.reporter_or_org} / `}{r.media}</small>
          <strong>{r.title} ↗</strong><time>{r.date}</time>
        </a></td>
        <td>{r.status}<br/><small>{r.claim_refs.map(i=>`주장 ${i}`).join(', ')}</small></td>
      </tr>)}</tbody>
    </table>
    {kpiFilter==='removed' && <p>{deduped_outlets.length?`제외 매체: ${deduped_outlets.join(', ')}`:'제외한 매체가 없습니다.'}</p>}
    {!filtered.length && kpiFilter!=='removed' && <p>검색 결과가 없습니다.</p>}
  </details>
}
