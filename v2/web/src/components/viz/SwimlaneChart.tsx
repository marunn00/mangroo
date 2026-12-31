import type { Analysis, Viz } from '../../api'
import Chart from './Chart'
import type { Filter } from './VizStage'

export default function SwimlaneChart({lane,sources,filter}:{lane:Viz['swimlane'];sources:Analysis['sources'];filter:Filter}) {
  const {trend,lanes,events} = lane
  const dates = trend.map(d=>d.date)
  const ids = events.map(e=>sources.findIndex(s=>s.url===e.url)+1)
  if(!events.length) return <p>자료에 발표 날짜가 없어 시간순으로 비교할 수 없습니다.</p>
  const counts = events.map(e=>events.filter(t=>e.lane===t.lane && e.date===t.date))
  const peak = Math.max(...counts.map(group=>group.length))
  const laneHeight = Math.max(52,Math.ceil(peak/3)*20+8)
  const laneTop=116, laneBottom=80
  return <>
    <div className="chart-lead"><h3>보도와 배경의 시간차</h3><span>자료 {events.length}건 / 기록일 기준</span></div>
    <Chart label="기록일별 자료 수와 네 가지 경로의 출처 위치" renderer="canvas" height={laneTop+laneHeight*lanes.length+laneBottom}
      select={(i,series)=>filter(series===1?[ids[i]]:ids.filter((_,j)=>events[j].date===dates[i]))}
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
          series:[{type:'line',data:trend.map(d=>d.count),symbol:'circle',symbolSize:8,lineStyle:{width:2},itemStyle:{color:p.blue},
            label:{show:true,position:'top',color:p.blue,fontWeight:700},areaStyle:{opacity:.09},tooltip:{formatter:'{b}  {c}건'}},
            {type:'scatter',xAxisIndex:1,yAxisIndex:1,symbolSize:dot,
              data:events.map((e,i)=>{
                const group=counts[i],j=group.indexOf(e)
                const x=(j%cols-(Math.min(cols,group.length-Math.floor(j/cols)*cols)-1)/2)*pitch
                const y=(Math.floor(j/cols)-(Math.ceil(group.length/cols)-1)/2)*pitch
                return {value:[e.date,e.lane],symbolOffset:[x,y],itemStyle:{color:colors[lanes.indexOf(e.lane)],opacity:1},
                  label:{show:dot>=12,formatter:String(ids[i]),color:p.sheet,fontWeight:700,fontSize:Math.min(11,dot*.6)},
                  tooltip:{formatter:()=>`[${ids[i]}] ${e.date}  ${e.tier}\n${e.title.match(/.{1,18}/g)?.join('\n')}`}}
              })}]
        }
      }}/>
    <div className="chart-links">{events.map((e,i)=><a href={e.url||'#article'} key={e.url} target={e.url?'_blank':undefined} rel="noreferrer" title={e.title}>[{ids[i]}] {sources[ids[i]-1]?.domain}</a>)}</div>
    <small>날짜 간격은 균등합니다. 위키는 수정일이고 위쪽 선은 해당 날짜의 자료 수입니다.</small>
  </>
}
