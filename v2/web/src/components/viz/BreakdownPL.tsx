import { Fragment, useState } from 'react'
import type { Viz } from '../../api'
import Chart from './Chart'
import type { Filter } from './VizStage'

export default function BreakdownPL({data,filter}:{data:Viz['breakdown_pl'];filter:Filter}) {
  const [open,setOpen] = useState(0)
  const grouped = !!data.annual?.length
  const annual = data.annual?.find(row=>row.issuer===(data.issuers?.[0] || data.issuer)) || data.annual?.[0]
  const [issuer,setIssuer] = useState('')
  const current = data.annual?.find(row=>row.issuer===issuer) || annual || data
  const {waterfall,tree} = current
  const industry = tree[0]?.category==='업황 부진 업종'
  const display = (n:number)=>current.unit==='KRW'?`${(n/10**12).toFixed(2)}조`:n.toLocaleString('ko-KR')
  function drill(i:number) {
    setOpen(i)
    filter(data.source_index?[data.source_index]:industry?[1]:[])
  }
  const baseline = waterfall.reduce((state,r)=>{
    const sum=r.kind==='total'?r.delta:state.sum+r.delta
    return {sum,values:[...state.values,r.kind==='total'?0:state.sum]}
  },{sum:0,values:[] as number[]}).values
  return <>
    {(data.annual?.length || 0)>1 && <div className="pivots">{data.annual!.map(row=><button key={row.issuer} aria-pressed={current.issuer===row.issuer} onClick={()=>setIssuer(row.issuer||'')}>{row.issuer}</button>)}</div>}
    <div className="chart-lead"><h3>{current.issuer?`${current.issuer} 연결 손익`:industry?'부진 업종 증감':'최근 두 기록일의 자료 증감'}</h3>
      {current.url?<a href={current.url} target="_blank" rel="noreferrer">[{current.source_index || '공시'}] {current.period} / {current.unit} ↗</a>:<span>{industry?'원문 [1] / 업종 수':'발표·수정일 / 자료 수'}</span>}</div>
    <div className="bridge">
      <table>
        <thead><tr>{(grouped?['구분',...new Set(current.waterfall.map(row=>row.name))]:['구분','이전','현재','차이']).map(x=><th key={x}>{x}</th>)}</tr></thead>
        <tbody>{tree.map((t,i)=><Fragment key={t.category}>
          <tr><td><button aria-expanded={open===i} onClick={()=>drill(i===open?-1:i)}>{i===open?'−':'+'} {t.category}</button></td>
            {grouped?t.children.map(child=><td key={child.name}>{display(child.amount||0)} <a href={child.note} target="_blank" rel="noreferrer">{child.name}</a></td>):<><td>{t.prev_label}</td><td>{t.curr_label}</td><td>{t.delta_note}</td></>}
          </tr>
          {i===open && t.children.map((c,j)=><tr className="detail" key={j}><td>{c.name}</td><td colSpan={3}>{c.status} / {c.note.startsWith('http')?<a href={c.note} target="_blank" rel="noreferrer">{c.name} 공시</a>:c.note}</td></tr>)}
        </Fragment>)}</tbody>
      </table>
      {grouped?<Chart label="3개 연도 연결 손익" height={310} draw={(p,w)=>{
        const years=[...new Set(waterfall.map(row=>row.name))]
        const metrics=[...new Set(waterfall.map(row=>row.kind))]
        return {legend:{top:0,textStyle:{color:p.sub}},grid:{left:42,right:12,top:36,bottom:w<480?58:36},
          xAxis:{type:'category',data:years,axisLabel:{color:p.ink,fontSize:w<480?11:13}},
          yAxis:{type:'value',axisLabel:{color:p.sub,formatter:display},splitLine:{lineStyle:{color:p.rule}}},
          series:metrics.map((metric,index)=>({type:'bar',name:metric,barMaxWidth:28,
            itemStyle:{color:[p.blue,p.green,p.signal][index]},
            data:years.map(year=>waterfall.find(row=>row.name===year && row.kind===metric)?.delta||0),
            tooltip:{valueFormatter:(value:number)=>`${value.toLocaleString('ko-KR')} ${current.unit||''}`}}))}}}/>:waterfall.length>0?<Chart label="단계별 증감과 누적 합계" height={310}
        select={i=>drill(data.issuer?Math.ceil(i/2):industry?0:Math.max(0,Math.min(tree.length-1,i-1)))} draw={(p,w)=>({
        grid:{left:36,right:12,top:36,bottom:w<480?82:56},
        xAxis:{type:'category',data:waterfall.map(x=>x.name),axisTick:{show:false},axisLabel:{interval:0,rotate:w<480?35:0,color:p.sub}},
        yAxis:{type:'value',minInterval:1,splitLine:{lineStyle:{color:p.rule}},axisLabel:{color:p.sub,formatter:display}},
        series:[
          {type:'bar',stack:'delta',stackStrategy:'all',silent:true,itemStyle:{color:'transparent'},data:baseline},
          {type:'bar',stack:'delta',stackStrategy:'all',barMaxWidth:72,data:waterfall.map(r=>({
            value:r.delta,itemStyle:{color:r.kind==='total'?p.blue:r.delta>0?p.signal:p.green},
            label:{show:true,position:'top',formatter:(r.kind==='delta'&&r.delta>0?'+':'')+display(r.delta),color:p.ink,fontSize:w<480?10:13,fontWeight:700},
            tooltip:{formatter:()=>`${r.name} ${r.delta.toLocaleString('ko-KR')} ${data.unit||''}`}}))}
        ]})}/>:<p>다른 날짜의 자료가 있어야 증감을 비교할 수 있습니다.</p>}
    </div>
  </>
}
