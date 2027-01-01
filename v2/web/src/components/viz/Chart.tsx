import { useLayoutEffect, useRef } from 'react'
import { init, use as registerCharts, type EChartsCoreOption } from 'echarts/core'
import { BarChart, LineChart, SankeyChart, ScatterChart } from 'echarts/charts'
import { DataZoomComponent, GridComponent, LegendComponent, ToolboxComponent, TooltipComponent } from 'echarts/components'
import { LabelLayout } from 'echarts/features'
import { CanvasRenderer, SVGRenderer } from 'echarts/renderers'

registerCharts([BarChart,LineChart,SankeyChart,ScatterChart,GridComponent,LegendComponent,TooltipComponent,ToolboxComponent,DataZoomComponent,LabelLayout,SVGRenderer,CanvasRenderer])

function palette(node:HTMLElement) {
  const css = getComputedStyle(node)
  const get = (key:string)=>css.getPropertyValue('--'+key).trim()
  return {ink:get('ink'),rule:get('rule'),paper:get('paper'),sheet:get('sheet'),sub:get('sub'),
    blue:get('blue'),green:get('green'),signal:get('signal'),rust:get('rust'),font:get('sans')}
}
type Palette = ReturnType<typeof palette>
type Props = {label:string; height:number; renderer?:'canvas'|'svg'; draw:(p:Palette,width:number)=>EChartsCoreOption; select?:(i:number,series:number,kind?:string)=>void}

export default function Chart({label,height,renderer='svg',draw,select}:Props) {
  const ref = useRef<HTMLDivElement>(null)
  useLayoutEffect(()=>{
    const node = ref.current!
    const instance = init(node,undefined,{renderer})
    function update() {
      if(!node.clientWidth) return
      instance.resize()
      const p = palette(node)
      instance.setOption({animation:false,textStyle:{fontFamily:p.font,color:p.ink},
        tooltip:{trigger:'item',renderMode:'richText',confine:true,transitionDuration:0,
          backgroundColor:p.sheet,borderColor:p.rule,textStyle:{color:p.ink,fontSize:13}},
        ...draw(p,node.clientWidth)},true)
    }
    instance.on('click', e=>select?.(e.dataIndex,e.seriesIndex??0,e.dataType))
    const resize = new ResizeObserver(update)
    resize.observe(node)
    const observe = new MutationObserver(update)
    observe.observe(document.documentElement,{attributes:true,attributeFilter:['data-mood','data-theme']})
    update()
    return ()=>{resize.disconnect();observe.disconnect();instance.dispose()}
  },[draw,renderer,select])
  return <div ref={ref} role="img" aria-label={label} className="plot" style={{height}}/>
}
