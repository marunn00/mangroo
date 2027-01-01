import type { Analysis } from '../../api'
import { SummaryTabs } from '../CitationReader'

export default function GlobalWarningBanner({data}:{data:Analysis}) {
  const w=data.viz?.warning_poster
  if(!w) return <SummaryTabs data={data}/>
  const bands=w.bands.filter(b=>b.count)
  return <section className="signal-banner" aria-label="검증 신호">
    <div>
      <h2>{w.headline_signal}</h2>
      <dl className="numbers">
        <div><dt>채택 출처</dt><dd>{w.total_sources}</dd></div>
        <div><dt>다른 매체</dt><dd>{w.independent_count}</dd></div>
        <div><dt>중복·미러 제외</dt><dd>{w.deduped_count}</dd></div>
      </dl>
      {w.claim_bands && <>
        <div className="legend"><b>검토 주장 {w.total_claims}건</b>{w.claim_bands.map(b=><span data-tone={b.tone} key={b.label}>{b.label} {b.count}</span>)}</div>
        {!!w.total_claims && <div className="stripes">{w.claim_bands.filter(b=>b.count).map(b=><div data-tone={b.tone} key={b.label} style={{flex:b.count}}/>)}</div>}
      </>}
      <div className="legend"><b>채택 출처 {w.total_sources}건</b></div>
      <div className="stripes">{bands.map(b=><div data-tone={b.tone} key={b.label} style={{flex:b.count}}/>)}</div>
      <div className="legend">{bands.map(b=><span data-tone={b.tone} key={b.label}>{b.label} {b.count}</span>)}</div>
      <small>다른 매체 수는 독립적으로 사실을 확인한 횟수가 아닙니다.</small>
    </div>
    <SummaryTabs data={data}/>
  </section>
}
