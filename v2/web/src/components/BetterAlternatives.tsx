import { counterEvidence, selectedSource, wikiCards, type Analysis, type Reading } from '../api'
import { OutletThumb } from './VisualHero'

const ROLES = [
  ['upstream_primary','발표 기관 자료'],
  ['past_prediction_receipt','과거 전망 대조'],
  ['cross_sector_domino','다른 업종의 영향'],
  ['steelman_counter','반대 근거'],
] as const

function plain(value:string) {
  return value
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]*)]\([^)]*\)/g, '$1')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/^[#>*\s-]+/gm, '')
    .replace(/[|#*_`~■●▪▶]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function titleOf(value:string) {
  return plain(value.split('|')[0])
}

function blurb(why:string, text:string) {
  const reason = plain(why)
  if (reason && reason.length<=90) return reason
  const sentence = plain(text).split(/(?<=다\.)\s|(?<=[.!?])\s/)[0] || ''
  return sentence
}

function Byline({item,data}:{item:Reading;data:Analysis}) {
  const source = data.sources.find(row => row.url===item.url)
  const date = item.published_at || item.date || source?.published_at || source?.date
  return <small>{item.sitename || source?.sitename || item.domain || source?.domain || '출처 미표기'} {date ? <time>{date.slice(0,10)}</time> : '발행일 미상'}</small>
}

export default function BetterAlternatives({data,filter}:{data:Analysis;filter:number[]}) {
  const groups = ROLES.map<{role:string;label:string;rows:Reading[]}>(([role,label])=>({
    role,label,rows:role==='steelman_counter' ? counterEvidence(data,filter) :
      (data.alternatives ?? []).filter(row=>row.role===role && row.url && row.title && selectedSource(data,row,filter))
  })).filter(group=>group.rows.length)
  const cards = wikiCards(data)
  if (!groups.length && !cards.length && !data.sector_comparators?.length) return null
  return <section className="related alternatives" data-alternatives>
    <h2>함께 읽을 자료</h2>
    {!!groups.length && <div className="alt-grid story-axes">{groups.map(({role,label,rows},i) => {
      const [row, ...rest] = rows
      const source = data.sources.find(item => item.url===row.url)
      const thumb = row.image || row.thumbnail || source?.image || source?.thumbnail || ''
      const filing = row.kind==='dart' || source?.kind==='dart'
      const description = filing ? '' : row.lines?.join(' ') || blurb(row.why || '', row.text || '')
      return <article key={role}>
        <h3><small>0{i+1}</small> {label}</h3>
          <Byline item={row} data={data}/>
          <a href={row.url} target="_blank" rel="noreferrer">
            <OutletThumb className="alt-thumb" name={row.sitename || source?.sitename || row.domain || source?.domain || row.title} src={thumb}/>
            {titleOf(row.title)}
          </a>
          {description && <p>{description}</p>}
          {!!rest.length && <details open={role==='steelman_counter'}>
            <summary>같은 갈래 {rest.length}건</summary>
            {rest.map(item => <div key={item.url}><Byline item={item} data={data}/><a href={item.url} target="_blank" rel="noreferrer">{titleOf(item.title)}</a></div>)}
          </details>}
      </article>
    })}</div>}
    {!!cards.length && <div className="alt-grid wiki-cards">{cards.map(card => <article key={card.url}>
      <h3>{card.term}</h3>
      {card.thumbnail && <img src={card.thumbnail} alt="" referrerPolicy="no-referrer" loading="lazy" decoding="async" onError={event => { event.currentTarget.hidden = true }}/>}
      <a href={card.url} target="_blank" rel="noreferrer">{card.summary}</a>
    </article>)}</div>}
    {!!data.sector_comparators?.length && <div>
      <h3>업종 비교 대상</h3>
      <p>업종 비교 대상이며 기사 전망의 증거가 아닙니다: {data.sector_comparators.map(row => `${row.sector} ${row.issuer}`).join(', ')}</p>
    </div>}
  </section>
}
