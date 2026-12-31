import { useState } from 'react'
import { format } from 'echarts/core'
import type { Source, Viz } from '../../api'
import Chart from './Chart'
import type { Filter } from './VizStage'

export default function RelationSankey({data,sources,filter}:{data:Viz['relation_sankey'];sources:Source[];filter:Filter}) {
  const [selected,setSelected]=useState(0)
  const evidence=data.evidence??[]
  const item=evidence[selected]
  const row=item && sources[item.source_index-1]
  const groups = ['요인','분야',data.evidence?'관계자':'관계자·매체']
  if(!data.links.length) return <p>요인, 분야, 관계자가 함께 명시된 문장을 찾지 못했습니다.</p>
  const maxN = Math.max(...groups.map(g=>data.nodes.filter(n=>n.group===g).length))
  return <>
    <div className="chart-lead"><h3>기사 속 연결 관계</h3><span>선 굵기 = 관련 문장 수</span></div>
    <div className="axis-title">{groups.map(g=><span key={g}>{g}</span>)}</div>
    <Chart label="요인과 분야, 관계자가 함께 나온 문장 수" height={Math.max(340,maxN*42)}
      select={(i,_,kind)=>{
        const names=kind==='edge'?[data.links[i].source,data.links[i].target]:[data.nodes[i].name]
        const hits=evidence.filter(e=>names.every(n=>[e.cause,e.sector,e.actor].includes(n)))
        if(hits.length)setSelected(evidence.indexOf(hits[0]))
        filter([...new Set(hits.map(e=>e.source_index))])
      }}
      draw={(p,w)=>({series:[{type:'sankey',left:6,right:6,top:12,bottom:12,nodeAlign:'justify',
        draggable:false,nodeGap:18,nodeWidth:w<520?8:14,emphasis:{focus:'adjacency'},
        lineStyle:{color:'gradient',curveness:.54,opacity:.28},blur:{lineStyle:{opacity:.06}},
        data:data.nodes.map(n=>{
          const depth=groups.indexOf(n.group)
          const fontSize=w<520?11:13
          const label=format.truncateText(n.name,(w-60)*(depth===1?.24:.36),`${fontSize}px ${p.font}`,'…')
          return {name:n.name,depth,itemStyle:{color:[p.signal,p.blue,p.green][depth]},
            tooltip:{formatter:()=>`${n.group} / ${n.name}`},
            label:{position:['right','inside','left'][depth],distance:4,color:p.ink,fontSize,
              formatter:()=>label,backgroundColor:p.sheet,padding:[1,2]}}
        }),links:data.links}]})}/>
    <small>동시 언급은 인과의 증명이 아닙니다. 영향 서술은 원문에서 영향 관계를 표현한 경우입니다.</small>
    {item && row && <>
      <div className="chart-links">{evidence.map((e,i)=><button key={i} aria-pressed={selected===i} onClick={()=>{setSelected(i);filter([e.source_index])}}>
        [{e.source_index}] {e.sector} / {e.actor}</button>)}</div>
      <div className="concept">
        <b>{item.kind} · {item.cause} / {item.sector} / {item.actor}</b>
        <p>{item.excerpt} <a href={row.url||'#article'} target={row.url?'_blank':undefined} rel="noreferrer">[{item.source_index}] {row.domain}</a></p>
      </div>
    </>}
  </>
}
