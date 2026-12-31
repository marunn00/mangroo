import * as Tabs from '@radix-ui/react-tabs'
import type { Analysis } from '../api'

const ROLES = [
  ['upstream_primary','① 1차 원문 직행'],
  ['past_prediction_receipt','② 작년 예측 영수증'],
  ['cross_sector_domino','③ 2차 도미노 파급 산업'],
  ['steelman_counter','④ 최강 반론'],
] as const

export default function BetterAlternatives({data,filter}:{data:Analysis;filter:number[]}) {
  const rows = data.alternatives ?? []
  return <section className="related alternatives">
    <h2>더 나은 대안</h2>
    <Tabs.Root defaultValue={ROLES[0][0]}>
      <Tabs.List aria-label="대안 경로">
        {ROLES.map(([role,label])=><Tabs.Trigger key={role} value={role}>{label}</Tabs.Trigger>)}
      </Tabs.List>
      {ROLES.map(([role])=><Tabs.Content key={role} value={role}>
        {rows.filter(row=>row.role===role).map(row=>{
          const index=data.sources.findIndex(source=>source.url===row.url)+1
          return <article key={row.url} hidden={filter.length>0 && !filter.includes(index)}>
          <a href={row.url} target="_blank" rel="noreferrer">{row.title} ↗</a>
          <p>{row.why} {row.published_at && <time dateTime={row.published_at}>{row.published_at}</time>}</p>
          {role==='past_prediction_receipt' && <div className="bridge"><div><b>과거 전망</b><blockquote>{row.text.replace(/^#+\s*/,'')}</blockquote></div><div><b>현재 기사</b><blockquote>{data.article.text.split('\n').find(line=>/\d+(?:억|%|조)/.test(line))}</blockquote></div></div>}
        </article>})}
        {!rows.some(row=>row.role===role) && <p>이 경로에서 조건을 통과한 링크가 없습니다.</p>}
      </Tabs.Content>)}
    </Tabs.Root>
    {!!data.sector_comparators?.length && <div>
      <h3>업종 비교 대상</h3>
      <p>업종 비교 대상이며 기사 전망의 증거가 아닙니다: {data.sector_comparators.map(row=>`${row.sector} ${row.issuer}`).join(', ')}</p>
      <table><tbody>{data.financial_context?.slice(0,3).map(row=><tr key={row.issuer}><th>{row.issuer}</th>{row.years.map(year=><td key={year.year}><a href={year.url}>{year.year}년 {year.매출액?.toLocaleString('ko-KR')}</a></td>)}</tr>)}</tbody></table>
    </div>}
  </section>
}
