import type { Analysis, Viz } from '../../api'
import Chart from './Chart'
import type { Filter } from './VizStage'

export default function SwimlaneChart({lane,sources,filter}:{lane:Viz['swimlane'];sources:Analysis['sources'];filter:Filter}) {
  const events = lane.events.filter(event=>event.date).sort((a,b)=>a.date.localeCompare(b.date))
  const lanes = [...new Set(events.map(event=>event.lane))]
  const dates = [...new Set(events.map(event=>event.date))]
  const byDate = dates.map(date=>({date,indices:events.flatMap((event,i)=>event.date===date?[i]:[])}))
  const keys = events.map((event,i) => {
    const index = sources.findIndex(source => source.url===event.url)
    if (index >= 0) return String(index + 1)
    return `H${i+1}`
  })
  if(!events.length) return null
  const counts = events.map(e=>events.filter(t=>e.lane===t.lane && e.date===t.date))
  const peak = Math.max(...counts.map(group=>group.length))
  const laneHeight = Math.max(52,Math.ceil(peak/3)*20+8)
  const laneTop=116, laneBottom=80
  return <>
    <div className="chart-lead"><h3>보도와 배경의 시간차</h3><span>자료 {events.length}건 / 기록일 기준</span></div>
    <Chart label={`기록일별 자료 수와 출처 위치: ${lanes.join(', ')}`} renderer="canvas" height={laneTop+laneHeight*lanes.length+laneBottom}
      select={(i,series)=>{
        const picked = series===1 ? [i] : byDate[i].indices
        const historyHit = picked.find(j => keys[j].startsWith('H') && events[j].url)
        if (series===1 && historyHit!=null) {
          window.open(events[historyHit].url, '_blank', 'noopener,noreferrer')
          return
        }
        const ids = picked.map(j => keys[j].startsWith('H') ? 0 : Number(keys[j])).filter(Boolean)
        if (ids.length) filter(ids)
      }}
      draw={(p,w)=>{
        const colors = [p.green,p.blue,p.sub,p.signal]
        const left = w<520?72:96
        const step = (w-left-12)/dates.length
        const pitch = Math.max(4,...Array.from({length:peak},(_,i)=>
          Math.floor(Math.min(26,step/(i+1),(laneHeight-6)/Math.ceil(peak/(i+1))))))
        const dot = pitch-2
        const cols = Math.max(1,Math.floor(step/pitch))
        const axis = {type:'category',data:dates,axisTick:{show:false},axisLine:{show:false},
          splitLine:{show:true,lineStyle:{color:p.rule,type:'dashed'}},axisLabel:{color:p.sub}}
        return {
          toolbox:{feature:{saveAsImage:{type:'png',name:'timeline',title:'PNG 저장'}}},
          dataZoom:dates.length>1?[{type:'slider',xAxisIndex:[0,1],height:22,left,right:12,bottom:12,
            minValueSpan:1,showDetail:false,borderColor:p.rule,fillerColor:p.blue+'33',handleStyle:{color:p.blue}}]:[],
          grid:[{left,right:12,top:24,height:72},{left,right:12,top:laneTop,bottom:laneBottom}],
          xAxis:[{...axis,axisLabel:{show:false}}, {...axis,gridIndex:1,axisLabel:{color:p.sub,fontSize:w<650?11:12,formatter:(d:string)=>(w<650?d.slice(2):d).replaceAll('-','.'),hideOverlap:true}}],
          yAxis:[{type:'value',minInterval:1,splitNumber:2,splitLine:{lineStyle:{color:p.rule}},axisLabel:{color:p.sub,formatter:'{value}건'}},
            {type:'category',gridIndex:1,data:lanes,inverse:true,axisLabel:{color:p.ink,fontSize:w<520?11:13,interval:0},
              axisTick:{show:false},axisLine:{show:false},splitArea:{show:true,areaStyle:{color:[p.paper,p.sheet]}}}],
          series:[{type:'bar',data:byDate.map(group=>group.indices.length),barMaxWidth:32,itemStyle:{color:p.blue},
            label:{show:true,position:'top',color:p.ink,fontWeight:700},tooltip:{formatter:'{b}  {c}건'}},
            {type:'scatter',xAxisIndex:1,yAxisIndex:1,symbolSize:dot,
              data:events.map((e,i)=>{
                const group=counts[i],j=group.indexOf(e)
                const x=(j%cols-(Math.min(cols,group.length-Math.floor(j/cols)*cols)-1)/2)*pitch
                const y=(Math.floor(j/cols)-(Math.ceil(group.length/cols)-1)/2)*pitch
                return {value:[e.date,e.lane],symbolOffset:[x,y],itemStyle:{color:colors[lanes.indexOf(e.lane)],opacity:1},
                  label:{show:dot>=12,formatter:keys[i],color:p.sheet,fontWeight:700,fontSize:Math.min(11,dot*.6)},
                  tooltip:{formatter:()=>`[${keys[i]}] ${e.date}  ${e.tier}\n${e.title.match(/.{1,18}/g)?.join('\n')}`}}
              })}]
        }
      }}/>
    <small>기록이 있는 날짜만 같은 간격으로 표시합니다. {lanes.includes('배경·위키') && '위키 자료는 수정일 기준입니다.'}</small>
    <ol className="milestones" aria-label="날짜별 주요 기록">{byDate.map(({date,indices})=>{
      const ids = indices.map(i=>Number(keys[i])).filter(Boolean)
      return <li key={date}>
        <header><time dateTime={date}>{date}</time> {indices.length}건
          {!!ids.length && <button onClick={()=>filter(ids)}>출처 추리기</button>}
        </header>
        {indices.map(i=><div key={i}>
          <small>{events[i].lane} [{keys[i]}]</small>
          <a href={events[i].url||'#article'} target={events[i].url?'_blank':undefined} rel="noreferrer">{events[i].title} ↗</a>
        </div>)}
      </li>
    })}</ol>
  </>
}
