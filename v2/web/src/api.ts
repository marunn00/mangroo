export const samples = [
  ['반도체 산업 기상도', 'https://www.yna.co.kr/view/AKR20261228061100003'],
  ['머스크 그록 4.8', 'https://www.aitimes.com/news/articleView.html?idxno=218906'],
  ['한국은행 거시', 'https://www.yna.co.kr/view/AKR20261226048700002'],
] as const

export type Photo = { url:string; credit:string; kind:string }
export type ExtractedTable = { caption:string; headers:string[]; rows:string[][] }
export type Source = {
  author?:string; date?:string; sitename?:string; tags?:string[]; highlights?:string[]; highlights_only?:boolean; rss_only?:boolean
  image?:string; favicon?:string; thumbnail?:string; credit?:string
  photos?:Photo[]; tables?:ExtractedTable[]
  title: string; url: string; domain: string; tier: string; published_at: string
  kind: 'article' | 'cross' | 'opposition' | 'wiki' | 'dart'; text: string
}
export type Story = {
  one_line_meaning:string
  accent_mood:'growth'|'alert'|'tech'|'policy'|string
  hero_numbers:{value:string; label:string; delta_note:string}[]
  visual_type:'sector_matrix'|'slope_jump'|'delta_diff'|'timeline_story'|string
  adaptive_data:{
    sectors:{name:string; note:string; value:string}[]
    points:{label:string; value:string}[]
    rows:{label:string; before:string; after:string}[]
    events:{date:string; title:string}[]
  }
  story_beats:{step:string; kicker:string; title:string; body:string; highlight_key:string; chart_view:string}[]
  what_if?: Decision['what_if']
}
export type Citation = {
  source_index:number; url:string; field:'text'|'title'; start:number; end:number
  quote:string; role:'original'|'comparison'|'filing'
}
export type Claim = {
  text: string; category: string; verdict: string; nuance: string[]; evidence_indices: number[]
  citations?: Citation[]
}
export type Article = Source & { via: string }
export type PressItem = {title:string; publisher:string; date:string; url:string; excerpt:string}
export function sourceItem(s:Source):PressItem {
  return {title:s.title, publisher:s.sitename || s.domain, date:s.published_at, url:s.url, excerpt:s.text}
}
export type Summary = Record<'easy' | 'five_w' | 'with_counter', string[]>
export type Band = {label:string; count:number; tone:string}
export type Viz = {
  warning_poster:{headline_signal:string; total_sources:number; independent_count:number; deduped_count:number; bands:Band[];total_claims?:number;claim_bands?:Band[]}
  swimlane:{lanes:string[];events:{date:string;lane:string;title:string;url:string;tier:string;weight:number}[];business?:{date:string;lane:string;title:string;url:string;tier:string;weight:number}[];trend:{date:string;count:number}[]}
  relation_sankey:{nodes:{name:string;group:string}[];links:{source:string;target:string;value:number}[];
    evidence?:{source_index:number;excerpt:string;actor:string;sector:string;cause:string;kind:string}[]}
  breakdown_pl:{issuer?:string;issuers?:string[];annual?:Viz['breakdown_pl'][];url?:string;source_index?:number;period?:string;unit?:string;waterfall:{name:string;delta:number;kind:string}[];tree:{
    category:string;prev_label:string;curr_label:string;delta_note:string;children:{name:string;status:string;note:string;amount?:number}[]
  }[]}
  keyword_basket:{keyword:string;support:number;lift:number;wiki_summary:string;wiki_url:string;
    related_sub:{term:string;lift:number;support:number;blurb:string;url:string}[];questions:{role:string;q:string}[]}[]
  source_audit:{kpi:{total:number;independent:number;deduped:number;verified_ratio:number};buckets:Band[];deduped_outlets:string[];rows:{
    other_outlet?:boolean;reporter_or_org:string;byline_type:string;media:string;tier:string;date:string;title:string;url:string;status:string;claim_refs:number[]
  }[]}
}
export const TIMEOUT = {network:7000,analysis:160000,report:190000,followup:70000,undo:5000}
export type Alternative = Source & {role:string;why:string}
export type Decision = {label:string;annual_facts:string[];what_if:{assumption:string;base:string;down:string;up:string;baseline?:number;growth?:number;unit?:string};
  pre_mortem:{scenario:string;trigger_signal:string;affected_party:string}[];
  action_deck:{sharp_questions:string[];one_paragraph_brief:string;verify_checklist:string[]}}
export type AnnualRow = {year:number;url:string;currency?:string;매출액?:number;영업이익?:number}
export type Mode = 'article'|'claim'
export type Argument = {point:string;quote:string;source_url:string;tier:string;start:number;end:number;source_sha256:string}
export type Counter = Argument & {attack_type:'ATTACK'|'UNDERCUT'|'AMENDS'|'OPINION'}
export type ClaimAudit = {
  hidden_premises:{premise:string;omission:string}[]
  counter_arguments:Counter[]
  steelman_balance:{support:Argument[];counter:Counter[]}
  refined_claim:string
}
export type Analysis = { alternatives?:Alternative[]; decision?:Decision; sector_comparators?:{sector:string;issuer:string}[]; financial_context?:{issuer:string;years:AnnualRow[]}[]
  mode?:Mode; claim_audit?:ClaimAudit; saved_example?:boolean
  cams?:{source_index?:number;quote_sha256:string}[]
  statements?:{speaker:string;statement_quote:string;change:'CONSISTENT'|'SHIFT';source_index:number}[]
  lens_insights?:Record<string,string>
  financial_statements?:{corp:string;years:{year:number;url:string;revenue_trillion:number|null;op_profit_trillion:number|null;yoy_pct:number|null}[]}[]
  citation_version?:number
  vector?:{status:string;related:(Recent & {distance:number})[]}; degraded?:string
  viz?:Viz
  id: string; input: string; article: Article; sources: Source[]; summary: Summary
  claims: Claim[]; timeline: {date:string; title:string; url:string; kind:string}[]
  counter_perspective: {title:string; lines:string[]; url:string} | null
  wiki_cards: {term:string; summary:string; url:string; for_me_one_liner:string; questions:string[]; thumbnail?:string}[]
  story?: Story
  story_blueprint?: Story
  model: string; trace: string[]
}
export type Dossier = { topic:string; markdown:string; personas:string[]; sources:Source[]; mode?:'storm'|'multi_perspective_gemini'|'extractive'
  outline?:string;cached?:boolean;reason?:string;conversation_log?:{perspective:string;dlg_turns:{user_utterance:string;answer:string}[]}[] }
export type Snapshot = { analyses:Analysis[]; claim_examples?:Analysis[]; storm:Dossier | Record<string,Dossier> }
export type Recent = {id:string; title:string; input:string; mode?:Mode}
export type Progress = Partial<Analysis> & { stage?: string; offline?:boolean; token?:string }
export type Turn = {question:string;answer:string;mode:string}

export type Reading = Pick<Source,'title'|'url'> & Partial<Source> & {why?:string;lines?:string[]}

export function compactWon(text:string) {
  return text.replace(/(?<![\d,])(?:\d{1,3}(?:,\d{3}){4,}|\d{13,})\s*(?:원|KRW)/g,amount=>
    `${(Number(amount.replace(/,|\s|원|KRW/g,''))/1e12).toLocaleString('ko-KR',{maximumFractionDigits:2})}조 원`)
}

export async function checkedAudit(data:Analysis) {
  const audit = data.claim_audit
  if (!audit) return data
  const sources = new Map(data.sources.map(s=>[s.url,s]))
  const digest = new Map<string,string>()
  for (const row of [...audit.steelman_balance.support,...audit.counter_arguments]) {
    const source = sources.get(row.source_url)
    if (!source || source.rss_only || !/^https?:\/\//.test(source.url) || !row.quote ||
        source.tier!==row.tier || !Number.isInteger(row.start) || row.start<0 || row.end!==row.start+Array.from(row.quote).length ||
        Array.from(source.text).slice(row.start,row.end).join('')!==row.quote) throw new RangeError('저장된 인용문과 출처가 일치하지 않습니다.')
    if (!digest.has(source.url)) {
      const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(source.text))
      digest.set(source.url,Array.from(new Uint8Array(hash),v=>v.toString(16).padStart(2,'0')).join(''))
    }
    if (digest.get(source.url)!==row.source_sha256) throw new RangeError('원문이 변경되어 인용을 중단했습니다.')
  }
  return data
}

export function selectedSource(data:Analysis, item:Reading, filter:number[]) {
  return !filter.length || filter.some(index=>data.sources[index-1]?.url===item.url)
}

export function counterEvidence(data:Analysis, filter:number[]=[]) {
  const rows = new Map<string,Reading>()
  const other = data.counter_perspective
  for (const source of data.sources) {
    if (source.kind==='opposition' && source.url && source.title) rows.set(source.url,source)
  }
  for (const row of data.alternatives ?? []) {
    if (row.role==='steelman_counter' && row.url && row.title) rows.set(row.url,row)
  }
  if (other?.url && other.title) rows.set(other.url,{...rows.get(other.url),...other})
  return [...rows.values()].filter(row=>selectedSource(data,row,filter))
}

export function wikiCards(data:Analysis) {
  return data.wiki_cards.flatMap(card=>{
    const source = data.sources.find(row=>row.kind==='wiki' && row.url===card.url)
    return card.term && card.url && source?.text.includes(card.summary) && /[.!?。！？]["'”’」』)]*$/.test(card.summary) ? [card] : []
  })
}

export function annualFigures(data:Analysis) {
  return data.financial_context?.map(({issuer,years}) => ({
    issuer, years:years.filter(row=>(!row.currency || row.currency==='KRW') && (row.매출액!=null || row.영업이익!=null))
      .sort((a,b) => b.year-a.year).slice(0,3).reverse()
  })).filter(company=>company.years.length) ?? []
}

export async function post<T>(path:string, body:unknown, timeout = TIMEOUT.network, signal?:AbortSignal): Promise<T> {
  const r = await fetch('/api/v2/'+path, {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body), signal:AbortSignal.any([AbortSignal.timeout(timeout),...(signal?[signal]:[])])})
  if (!r.ok) throw Error((await r.json()).detail || '요청을 처리하지 못했습니다.')
  return r.json()
}

export function matchesSource(ref:Citation, sources:Source[]) {
  if (!ref || !Number.isInteger(ref.source_index) || !Number.isInteger(ref.start) || ref.start<0 ||
      !Number.isInteger(ref.end) || !ref.quote || (ref.field!=='title' && ref.field!=='text')) return false
  const source = sources[ref.source_index-1]
  if (!source || source.url!==ref.url || typeof source[ref.field]!=='string') return false
  if (ref.role==='original') {
    if (ref.source_index!==1 || source.kind!=='article') return false
  } else {
    if (ref.source_index===1 || ref.field!=='text' || !source.url) return false
    if (ref.role==='filing' ? source.kind!=='dart' :
        ref.role!=='comparison' || !['cross','opposition'].includes(source.kind)) return false
  }
  const chars = Array.from(source[ref.field])
  return ref.end<=chars.length && chars.slice(ref.start,ref.end).join('')===ref.quote
}

function savedClaim(claim:Claim, data:Analysis):Claim {
  const refs = Array.isArray(claim.citations) ? claim.citations : []
  const [original, other] = refs
  const anchored = original?.role==='original' && original.quote===claim.text &&
    matchesSource(original,data.sources) && data.sources[0].url===data.article.url &&
    data.sources[0][original.field]===data.article[original.field]
  if (data.citation_version===1 && anchored && refs.length<=2 &&
      (refs.length===1 || matchesSource(other,data.sources))) {
    if (other?.role==='filing' && claim.verdict==='사실' &&
        claim.evidence_indices.length===1 && claim.evidence_indices[0]===other.source_index) return claim
    if ((!other || other.role==='comparison') && claim.verdict==='불확실' && !claim.evidence_indices.length) return claim
  }
  return {...claim,verdict:'불확실',evidence_indices:[],citations:anchored?[original]:[],nuance:[]}
}

export function savedArticle(data:Analysis):Analysis {
  const claims = data.claims.map(c=>savedClaim(c,data))
  if (data.citation_version===1 && claims.every((c,i)=>c===data.claims[i])) return data
  const quotes = claims.filter(c=>c.citations?.length).map(c=>`“${c.text}” [1]`)
  const brief = `${quotes.join(' ') || data.article.title+' [1]'} 저장된 인용을 모두 확인할 수 없어 일부 판정을 보류했습니다.`
  const decision = data.decision && {...data.decision,action_deck:{...data.decision.action_deck,one_paragraph_brief:brief}}
  const story = data.story && {...data.story,story_beats:data.story.story_beats.map(beat=>
    beat.step==='02' ? {...beat,body:brief} : beat)}
  const audit = data.viz?.source_audit
  const checked = claims.filter(c=>c.evidence_indices.length).length
  const viz = data.viz && audit && {...data.viz,
    warning_poster:{...data.viz.warning_poster,claim_bands:undefined,headline_signal:'저장된 인용을 다시 확인하세요'},
    source_audit:{...audit,kpi:{...audit.kpi,verified_ratio:claims.length ? checked/claims.length : 0},
      rows:audit.rows.map((row,i)=>({...row,claim_refs:claims.flatMap((c,j)=>
        (i===0 ? c.citations?.length : c.evidence_indices.includes(i+1)) ? [j+1] : [])}))}}
  return {...data,claims,decision,story,story_blueprint:story,viz}
}

export async function snapshot(signal?:AbortSignal):Promise<Snapshot> {
  const r = await fetch('/snapshot_v2.json', {
    signal:AbortSignal.any([AbortSignal.timeout(TIMEOUT.network),...(signal?[signal]:[])])
  })
  if (!r.ok) throw Error('저장본을 찾지 못했습니다.')
  const stored:Snapshot = await r.json()
  return {...stored,analyses:stored.analyses.map(savedArticle)}
}

export function analyze(input:string,signal:AbortSignal,update:(progress:Progress)=>void,mode:Mode='article') {
  return stream<Analysis>('analyze',{input,mode},signal,update)
}

export async function stream<T>(path:string,body:unknown, signal:AbortSignal, update:(progress:Progress)=>void) {
  const r = await fetch(`/api/v2/${path}/stream`, {method:'POST', body:JSON.stringify(body),
    headers:{'Content-Type':'application/json'}, signal})
  if (!r.ok || !r.body || !r.headers.get('Content-Type')?.includes('text/event-stream')) throw Error('연결 오류')
  const stream = r.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  while (true) {
    const {value,done} = await stream.read()
    if (done) throw Error('분석 연결이 끊겼습니다.')
    buffer += value
    const frames = buffer.split('\n\n')
    buffer = frames.pop()!
    for (const frame of frames) {
      const [kind, line] = frame.split('\n')
      const data = JSON.parse(line.slice(6))
      if (kind === 'event: error') throw new RangeError(data.message)
      if (kind === 'event: done') return data as T
      update(data)
    }
  }
}
