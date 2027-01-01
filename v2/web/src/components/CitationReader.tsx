import * as Hover from '@radix-ui/react-hover-card'
import * as Tabs from '@radix-ui/react-tabs'
import { ArrowUpRight, Download } from 'lucide-react'
import { compactWon, matchesSource, type Analysis, type Source } from '../api'
export { matchesSource }

export const citationLabel = {original:'기사 원문',comparison:'비교 보도 · 독립 검증 아님',filing:'공시 수치 일치'}

export function articleMarkdown(d:Analysis) {
  const sections = modes.map(([mode,title])=>`## ${title}\n\n- ${d.summary[mode].join('\n- ')}`)
  const claims = d.claims.map((c,index)=>{
    const refs = (c.citations || []).filter(ref=>matchesSource(ref,d.sources))
    const original = refs.some(ref=>ref.role==='original' && ref.quote===c.text)
    const verified = original && refs.some(ref=>ref.role==='filing' && c.evidence_indices.includes(ref.source_index))
    const quotes = original ? refs.map(ref=>
      `> ${citationLabel[ref.role]} [${ref.source_index}] · ${ref.field==='title'?'제목':'본문'} ${ref.start+1}–${ref.end}자\n> “${ref.quote.replaceAll('\n','\n> ')}”`) : []
    return [`### 주장 ${index+1} · ${verified?c.verdict:'불확실'}`,`${c.text}${original?' [1]':' · 원문 인용 미확인'}`,...quotes,
      ...(original && (verified || !c.evidence_indices.length) ? [c.nuance.join(' ')] : [])].join('\n\n')
  })
  const audit = d.viz?.source_audit
  const board = audit ? ['## 출처 점검',
    `검토 자료 ${audit.kpi.total}건, 중복·전재로 제외한 자료 ${audit.kpi.deduped}건, 남은 자료 ${audit.rows.length}건. 비교 보도는 독립 검증이 아닙니다.`,
    ...audit.rows.map((row,i)=>`- [${i+1}] ${row.status} / ${row.tier} / ${row.media} / ${row.date}`)] : []
  return [...sections,'## 주장 검토',...claims,...board,'## 연표',
    ...d.timeline.map(e=>`${e.date} ${e.title} ${e.url}`)].join('\n\n')
}

export function download(title:string, body:string, sources:Source[]) {
  const notes = sources.map((s,i)=>`[${i+1}] ${s.title} ${s.published_at?.slice(0,10) || ''} ${s.url}`).join('\n\n')
  const anchor = document.createElement('a')
  anchor.href = URL.createObjectURL(new Blob([`# ${title}\n\n${body}\n\n## 출처\n\n${notes}`],{type:'text/markdown;charset=utf-8'}))
  anchor.download = title.replace(/[^\w가-힣 -]/g,'').slice(0,60)+'.md'
  anchor.click()
  URL.revokeObjectURL(anchor.href)
}

export function Cite({s,label,entity=false}:{s:Source; label:string; entity?:boolean}) {
  return <Hover.Root openDelay={160} closeDelay={120}>
    <Hover.Trigger asChild>
      <a href={s.url||'#article'} target={s.url?'_blank':undefined} rel="noreferrer"
         className={entity?'entity':'cite'} aria-label={`${label} ${s.title}`}>{label}</a>
    </Hover.Trigger>
    <Hover.Portal>
      <Hover.Content className="preview" collisionPadding={12} sideOffset={8}>
        <small>{s.domain}　{s.tier}　{s.published_at?.slice(0,10)}</small>
        <h3>{s.title}</h3>
        {s.kind!=='dart' && s.kind!=='wiki' && <p>{s.text.slice(0,230)}</p>}
        {s.url && <a href={s.url} target="_blank" rel="noreferrer">원문 열기 ↗</a>}
      </Hover.Content>
    </Hover.Portal>
  </Hover.Root>
}

export function Inline({text,data}:{text:string;data:Analysis}) {
  const terms = data.wiki_cards.map(w=>w.term.replace(/ \(.+$/, '').replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).filter(Boolean)
  const pattern = new RegExp(`(\\[\\d+\\]${terms.length?'|'+terms.join('|'):''})`,'g')
  return compactWon(text).split(pattern).map((part,i)=>{
    if (i%2===0) return part
    const n = Number(part.slice(1,-1))
    const row = n?data.sources[n-1]:data.sources.find(r=>r.kind==='wiki' && r.title.startsWith(part))
    return row?<Cite key={i} s={row} label={part} entity={!n}/>:part
  })
}

const modes = [['easy','핵심 요약'],['five_w','사실관계'],['with_counter','반론']] as const
const tiers:Record<string,string> = { T1:'공식', T2:'기관', T3:'보도', T4:'비공식' }

export function ArticleHeader({data:d}:{data:Analysis}) {
  const a=d.article
  return <header id="article" className="article-heading">
    <div className="meta">
      <span>{a.tier} {tiers[a.tier]}</span>
      <span>{d.claims.some(c=>c.category==='forecast')?'전망·보류':d.claims.some(c=>c.category==='benchmark')?'성능 평가':'사실 진술'}</span>
      <small>{a.sitename||a.domain}　{a.author}　{a.published_at?.slice(0,10)}</small>
      {a.url && <a href={a.url} target="_blank" rel="noreferrer">원문 <ArrowUpRight/></a>}
    </div>
    <h1>{a.title}</h1>
  </header>
}

export function SummaryTabs({data:d}:{data:Analysis}) {
  return <Tabs.Root defaultValue="easy" className="summaries">
    <Tabs.List aria-label="요약 방식">{modes.map(([key,label])=>
      <Tabs.Trigger key={key} value={key}>{label}</Tabs.Trigger>)}</Tabs.List>
    {modes.map(([key])=><Tabs.Content key={key} value={key}>
      <ul>{d.summary[key].map((s,i)=><li key={i}><Inline text={s} data={d}/></li>)}</ul>
    </Tabs.Content>)}
  </Tabs.Root>
}

export default function CitationReader({data:d}:{data:Analysis}) {
  const a = d.article
  const excerpts = a.text.split(/\n+|(?<=[.!?])\s+/).filter(s=>s.trim() && s!==a.title)
  function save() {
    download(a.title,articleMarkdown(d),d.sources)
  }
  return <article>
    <section className="excerpts">
      <h2>원문 발췌</h2>
      {(excerpts.length ? excerpts : [a.text]).slice(0,4).map((s,i)=>
        <p key={i}><Inline text={s.slice(0,480)} data={d}/> <Cite s={a} label="[1]"/></p>)}
      <div className="terms">{d.sources.filter(r=>r.kind==='wiki').map(s=><Cite key={s.url} s={s} label={s.title} entity/>)}</div>
    </section>
    <div className="trace">
      <details><summary>전체 출처</summary>
        {d.sources.map((s,i)=><p key={s.url}><Cite s={s} label={`[${i+1}]`}/> {s.title}</p>)}
      </details>
      <button onClick={save}><Download/> .md 저장</button>
    </div>
  </article>
}
