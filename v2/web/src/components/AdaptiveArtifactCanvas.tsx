import { lazy, Suspense } from 'react'
import { Cloud, CloudSun, Sun, TextQuote } from 'lucide-react'
import type { Analysis, AnnualRow, Article } from '../api'
import { ArticlePhotos } from './VisualHero'
import { Inline } from './CitationReader'
import GlobalWarningBanner from './viz/GlobalWarningBanner'
import type { Filter } from './viz/VizStage'
import './Story.css'

const SwimlaneChart = lazy(() => import('./viz/SwimlaneChart'))
const RelationSankey = lazy(() => import('./viz/RelationSankey'))
const BreakdownPL = lazy(() => import('./viz/BreakdownPL'))
const KeywordMBA = lazy(() => import('./viz/KeywordMBA'))

function percent(value:string) {
  const match = value.trim().replace('−','-').match(/^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*%$/)
  return match ? Number(match[1].replaceAll(',','')) : null
}

function Excerpt({article, terms, children, passage}:{article:Article; terms:string[]; children:React.ReactNode; passage?:string}) {
  const lines = article.text.split('\n')
  const matches = terms.map(term => {
    const pattern = new RegExp((/^[\d.+−-]/.test(term) ? '(?<![\\d.,+−-])' : '') + term.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'))
    return lines.find(line => pattern.test(line))
  })
  const quotes = passage ? [passage] : [...new Set(matches)]
  return <details className="story-mark">
    <summary>{children}<span className="mark-link">원문 확인</span></summary>
    {quotes.map(line => line ? <blockquote key={line}>{line}</blockquote> : <p key="missing">본문에서 같은 표기를 찾지 못했습니다.</p>)}
    {article.url && <a href={article.url} target="_blank" rel="noreferrer">{article.domain} 원문 열기 ↗</a>}
  </details>
}

const outlooks = [
  ['맑음',Sun,'clear'],['대체로 맑음',CloudSun,'fair'],['흐림',Cloud,'cloudy'],['기타 언급',TextQuote,'other'],
] as const

function SectorMatrix({article,sectors}:{article:Article; sectors:{name:string;note:string;value:string}[]}) {
  const lines = article.text.split(/\n+|(?<=[.!?])\s+/)
  const rows = sectors.map(row=>{
    const mentions = lines.filter(line=>line.includes(row.name))
    const passage = mentions.find(line=>/맑음|흐림/.test(line)) ?? mentions[0]
    const label = passage?.match(/대체로 맑음|맑음|흐림/g)?.at(-1) || '기타 언급'
    return {row,passage,label}
  })
  if (!rows.some(r=>r.label!=='기타 언급')) return <div className="story-sectors">{rows.map(({row})=>
    <Excerpt key={row.name} article={article} terms={[row.name]}><b>{row.name} {row.value}</b><span>{row.note}</span></Excerpt>)}</div>
  return <div className="weather-map">
    <h3>업종별 전망</h3>
    <p>본문에서 각 업종을 직접 언급한 문장 기준입니다. 업종을 눌러 확인하세요.</p>
    {outlooks.map(([label,Icon,tone])=>{
      const group = rows.filter(r=>r.label===label)
      return group.length>0 && <section key={tone} data-tone={tone}>
        <h4><Icon aria-hidden/>{label} <span>{group.length}</span></h4>
        <div>{group.map(({row,passage})=>
          <Excerpt key={row.name} article={article} terms={[row.name]} passage={passage}><b>{row.name}</b></Excerpt>)}</div>
      </section>
    })}
  </div>
}

function Track({value,min,span}:{value:number;min:number;span:number}) {
  return <span className="story-track" aria-hidden>
    <i style={{left:`${(Math.min(0,value)-min)/span*100}%`,width:`${Math.abs(value)/span*100}%`,background:value<0?'var(--signal)':'var(--blue)'}}/>
    <em style={{left:`${-min/span*100}%`}}/>
  </span>
}

function Points({article, points}:{article:Article; points:{label:string;value:string}[]}) {
  const values = points.map(point => percent(point.value))
  const numbers = values.filter(value => value!=null)
  const min = Math.min(0,...numbers)
  const max = Math.max(0,...numbers)
  const span = max-min
  return <>
    {span>0 && <small className="story-axis"><span>{min}%</span>백분율 눈금<span>{max}%</span></small>}
    {points.map((point,i) => {
      const value = values[i]
      return <Excerpt key={i} article={article} terms={[point.value]}>
        <span>{point.label}</span><b>{point.value}</b>
        {span>0 && value!=null && <Track value={value} min={min} span={span}/>}
      </Excerpt>
    })}
  </>
}

function Originals({article}:{article:Article}) {
  const tables = article.tables?.filter(table => table.rows.length) || []
  return <div className="story-originals">
    {!!tables.length && <h2>기사에 실린 표</h2>}
    {tables.map((table,i) => {
      const title = table.caption || `원문 표 ${i+1}`
      return <div className="story-table" tabIndex={0} role="region" aria-label={title} key={i}>
        <table><caption>{title}</caption>
          <thead><tr>{table.headers.map((cell,j) => <th scope="col" key={j}>{cell}</th>)}</tr></thead>
          <tbody>{table.rows.map((row, index) => <tr key={index}>{row.map((cell,j) => <td key={j}>{cell}</td>)}</tr>)}</tbody>
        </table>
      </div>
    })}
    <ArticlePhotos article={article}/>
  </div>
}

const metrics = ['매출액','영업이익'] as const
const changeFormat = new Intl.NumberFormat('ko-KR', {style:'percent',signDisplay:'exceptZero',minimumFractionDigits:1})
const trillion = (amount:number) => `${(amount/1e12).toFixed(1)}조`

function BarList({years,metric}:{years:(AnnualRow & {yoy_pct?:number|null})[];metric:typeof metrics[number]}) {
  const rows = years.flatMap(({year,[metric]:amount,yoy_pct}) => {
    if (amount == null) return []
    const prev = years.find(row => row.year === year-1)?.[metric]
    const rate = metric==='매출액' && yoy_pct!=null ? yoy_pct/100 : prev ? (amount-prev)/Math.abs(prev) : null
    return [{year,amount,change:rate==null ? '' : changeFormat.format(rate)}]
  })
  if (!rows.length) return null
  const latest = rows.at(-1)?.change
  const amounts = rows.map(row => row.amount)
  const min = Math.min(0,...amounts)
  const span = Math.max(0,...amounts) - min
  return <div>
    <h4>{metric} <span>{amounts.map(trillion).join(' → ') + (latest ? ` (${latest})` : '')}</span></h4>
    <ol aria-label={metric}>
      {rows.map(({year,amount,change}) => <li key={year}>
        <span>{year}년</span>
        {span > 0 && <Track value={amount} min={min} span={span}/>}
        <strong>{trillion(amount)}원</strong>
        {change && <small aria-label={`전년 대비 ${change}`}>{change}</small>}
      </li>)}
    </ol>
  </div>
}

export function AnnualResults({companies}:{companies:NonNullable<Analysis['financial_context']>}) {
  return <section className="annual-results" aria-label="OpenDART 연간 실적">
    <h2>OpenDART 연간 실적</h2>
    <p>단위는 조 원입니다. 증감률은 전년 대비 변화액을 전년 실적의 절댓값으로 나눴습니다.</p>
    {companies.map(({issuer,years}) => <section key={issuer}>
      <h3>{issuer}</h3>
      <div className="annual-metrics">{metrics.map(metric => <BarList key={metric} metric={metric} years={years}/>)}</div>
      <div className="annual-filings">{years.map(({year,url}) => url && <a key={year} href={url} target="_blank" rel="noreferrer"
        aria-label={`${issuer} ${year}년 사업보고서`}>{year}년 사업보고서 ↗</a>)}</div>
    </section>)}
  </section>
}

function datedEvents(data:Analysis) {
  const swim = data.viz?.swimlane
  const dated = swim?.events.filter(event=>event.date && event.lane) ?? []
  return dated.length ? dated : swim?.business?.filter(event=>event.date && event.lane) ?? []
}

export function chartViews(data:Analysis) {
  const {article,viz,story} = data
  const adaptive = story?.adaptive_data
  const breakdown = viz?.breakdown_pl
  const available:Record<string,boolean> = {
    sector_matrix:!!adaptive?.sectors.length,
    slope_jump:!!adaptive?.points.length,
    delta_diff:!!adaptive?.rows.some(row=>row.before && row.after) || !!adaptive?.points.length,
    claims:!!data.claims.length,
    timeline:!!datedEvents(data).length,
    signal:!!viz?.warning_poster.total_sources,
    table:!!(article.image || article.photos?.some(photo=>photo.url) || article.tables?.some(table=>table.rows.length)),
    breakdown:!!(breakdown?.waterfall.length || breakdown?.annual?.some(row=>row.waterfall.length) || breakdown?.tree.length),
    sankey:!!viz?.relation_sankey.links.length && !!viz.relation_sankey.nodes.length,
    keywords:!!viz?.keyword_basket.some(item=>item.related_sub.length),
  }
  available.timeline_story = available.timeline
  const beats = story?.story_beats.filter(beat=>available[beat.chart_view]) ?? []
  const choices = [['timeline','시간 흐름'],['signal','검증 신호'],['table','원문 자료'],['breakdown','증감 분석'],['sankey','관계'],['keywords','용어']]
  const extra = choices.filter(([view])=>available[view] && !beats.some(beat=>beat.chart_view===view || (view==='timeline' && beat.chart_view==='timeline_story')))
  return {beats,extra}
}

export default function AdaptiveArtifactCanvas({data, view, filter, explore}:{data:Analysis; view:string; filter:Filter; explore:(query:string)=>void}) {
  const adaptive = data.story?.adaptive_data
  let body = null
  const points = adaptive?.points || []
  if (view==='sector_matrix') {
    const sectors = adaptive?.sectors || []
    body = sectors.length ? <SectorMatrix article={data.article} sectors={sectors}/> : null
  } else if (view==='slope_jump' || view==='delta_diff') {
    const rows = view==='delta_diff' ? (adaptive?.rows || []).filter(row => row.before && row.after) : []
    body = rows.length
      ? <><h3>이전과 이후</h3>{rows.map(row =>
        <Excerpt key={row.label+row.before} article={data.article} terms={[row.before,row.after]}>
          <span>{row.label}</span><b>{row.before} → {row.after}</b>
        </Excerpt>)}</>
      : points.length ? <Points points={points} article={data.article}/> : null
  } else if (view==='timeline' || view==='timeline_story') {
    const swim = data.viz?.swimlane
    if (swim) {
      const events = datedEvents(data)
      body = <SwimlaneChart lane={{...swim,events}} sources={data.sources} filter={filter}/>
    }
  } else if (view==='signal') {
    body = <GlobalWarningBanner data={data}/>
  } else if (view==='table') {
    body = <Originals article={data.article}/>
  } else if (view==='sankey' && data.viz) body = <RelationSankey data={data.viz.relation_sankey} sources={data.sources} filter={filter}/>
  else if (view==='keywords' && data.viz) body = <KeywordMBA basket={data.viz.keyword_basket.filter(item=>item.related_sub.length)} sources={data.sources} explore={explore} filter={filter}/>
  else if (view==='breakdown' && data.viz) body = <BreakdownPL data={data.viz.breakdown_pl} filter={filter}/>
  else if (view==='claims' && data.claims.length) body = <ol className="claim-list">{data.claims.map(claim => <li key={claim.text}><b>{claim.verdict}</b> <Inline text={claim.text} data={data}/></li>)}</ol>
  if (!body) return null
  return <div data-canvas data-view={view}>
    <Suspense fallback={<p role="status">차트를 읽고 있습니다.</p>}>{body}</Suspense>
  </div>
}
