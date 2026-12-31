import * as Tabs from '@radix-ui/react-tabs'
import type { Analysis, Viz } from '../../api'
import SwimlaneChart from './SwimlaneChart'
import RelationSankey from './RelationSankey'
import BreakdownPL from './BreakdownPL'
import KeywordMBA from './KeywordMBA'

export type Filter = (indices:number[])=>void
export default function VizStage({viz,sources,explore,filter}:{viz:Viz;sources:Analysis['sources'];explore:(q:string)=>void;filter:Filter}) {
  return <Tabs.Root defaultValue="time" className="viz-stage" onValueChange={()=>filter([])}>
    <Tabs.List aria-label="시각화 종류">
      <Tabs.Trigger value="time">시간 흐름</Tabs.Trigger>
      <Tabs.Trigger value="flow">관계도</Tabs.Trigger>
      <Tabs.Trigger value="delta">증감 분석</Tabs.Trigger>
      <Tabs.Trigger value="terms">키워드</Tabs.Trigger>
    </Tabs.List>
    <Tabs.Content value="time"><SwimlaneChart lane={viz.swimlane} sources={sources} filter={filter}/></Tabs.Content>
    <Tabs.Content value="flow"><RelationSankey data={viz.relation_sankey} sources={sources} filter={filter}/></Tabs.Content>
    <Tabs.Content value="delta"><BreakdownPL data={viz.breakdown_pl} filter={filter}/></Tabs.Content>
    <Tabs.Content value="terms"><KeywordMBA basket={viz.keyword_basket} sources={sources} explore={explore} filter={filter}/></Tabs.Content>
  </Tabs.Root>
}
