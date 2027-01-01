import { useEffect, useId, useRef, useState } from 'react'
import { ArrowUpRight, ChevronLeft, ChevronRight } from 'lucide-react'
import { compactWon, post, TIMEOUT, type Analysis, type Citation, type Source } from '../api'
import { citationLabel, matchesSource } from './CitationReader'
import './EvidenceDesk.css'

const actions = { brief: '주장과 대조', challenge: '반론 찾기' }
type Mode = keyof typeof actions
type Review = { observation: string; quote: string; question: string; mode: Mode }
type Connection = { ready: boolean; sdk: boolean }
type Selection = { id: string; claim: string; source_index: number; url: string; excerpt: string }

function readableUrl(url: string) {
  return URL.canParse(url) && ['http:', 'https:'].includes(new URL(url).protocol)
}

function passages(text: string, ref?: Citation) {
  // Selection.excerpt accepts 600 Unicode code points, not UTF-16 units.
  const split = (part:string) => part.match(/[^\r\n]{1,600}/gu)?.filter(line => line.trim()) ?? []
  if (!ref) return { parts:split(text), anchor:0 }
  if (ref.field==='title') return { parts:[ref.quote,...split(text)], anchor:0 }
  const chars = Array.from(text)
  const before = split(chars.slice(0,ref.start).join(''))
  const quoted = ref.quote.match(/[\s\S]{1,600}/gu) ?? []
  return { parts:[...before,...quoted,...split(chars.slice(ref.end).join(''))], anchor:before.length }
}

function ReviewActions({ selection, sdk }: { selection: Selection; sdk: boolean }) {
  const notice = useId()
  const request = useRef<AbortController | null>(null)
  const [busy, setBusy] = useState<Mode>()
  const [result, setResult] = useState<Review>()
  const [failure, setFailure] = useState<{ mode: Mode; message: string }>()
  useEffect(() => () => request.current?.abort(), [])

  function cancel() {
    request.current?.abort()
    request.current = null
    setBusy(undefined)
  }

  async function review(mode: Mode) {
    if (request.current) return
    const controller = new AbortController()
    request.current = controller
    setBusy(mode)
    setFailure(undefined)
    try {
      const answer = await post<Review>('codex/review', { ...selection, mode }, TIMEOUT.followup, controller.signal)
      if (controller.signal.aborted) return
      if (answer.mode !== mode || typeof answer.observation !== 'string' ||
          typeof answer.question !== 'string' || typeof answer.quote !== 'string' ||
          !selection.excerpt.includes(answer.quote)) {
        throw Error('검토 내용이나 인용문이 선택한 발췌와 일치하지 않습니다.')
      }
      setResult(answer)
    } catch (error) {
      if (controller.signal.aborted) return
      const message = error instanceof Error && error.name === 'TimeoutError'
        ? '검토 시간이 초과됐습니다.'
        : '선택한 발췌의 검토 결과를 확인하지 못했습니다. 다시 시도해 주세요.'
      setFailure({ mode, message })
    } finally {
      if (!controller.signal.aborted) {
        request.current = null
        setBusy(undefined)
      }
    }
  }

  return <div className="ed-review">
    <div className="ed-row">
      <p id={notice}>버튼을 누르면 선택한 주장과 위 발췌를 OpenAI에 보냅니다.
        {sdk && ' 반론 찾기 요청은 이 기기의 Codex 기록에 남을 수 있습니다.'}</p>
      <div className="ed-buttons">
        {(Object.keys(actions) as Mode[]).filter(mode => sdk || mode !== 'challenge').map(mode =>
          <button type="button" key={mode} disabled={!!busy} aria-describedby={notice} onClick={() => review(mode)}>
            {actions[mode]}{failure?.mode === mode && ' 재시도'}
          </button>)}
      </div>
    </div>
    <div role="status">{busy && <>{actions[busy]} 검토 중… <button type="button" onClick={cancel}>취소</button></>}</div>
    {failure && <p role="alert">{failure.message}</p>}
    <div aria-live="polite" aria-busy={!!busy}>
      {result && <div className="ed-opinion">
        <strong>{busy || failure ? '이전 ' : ''}Codex 검토 의견 · {actions[result.mode]}</strong>
        <small> 기존 판정에는 반영되지 않습니다.</small>
        <p>{result.observation}</p>
        {result.quote ? <blockquote>{result.quote}</blockquote> : <small>발췌에서 인용할 근거가 부족합니다.</small>}
        {result.question && <p><b>더 확인할 점</b>　{result.question}</p>}
      </div>}
    </div>
  </div>
}

function sourceRole(source: Source, number: number, evidence: number[]) {
  if (source.kind === 'article') return '기사 원문'
  return evidence.includes(number) ? '기존 근거' : '비교 후보'
}

function Reader({ data }: { data: Analysis }) {
  const [attempt, setAttempt] = useState(0)
  const [connection, setConnection] = useState<Connection>()
  const [claimIndex, setClaimIndex] = useState(0)
  const [picked, setPicked] = useState<number>()
  const [position, setPage] = useState<number>()
  const claim = data.claims[claimIndex]
  const sources = data.sources.map((source, i) => ({ source, number: i + 1 }))
    .filter(({ source }) => readableUrl(source.url))
  const readable = sources.filter(({ source }) => source.text?.trim())
  const external = readable.filter(({ source }) => source.kind !== 'article' && source.url !== data.article.url)
  const refs = claim?.citations?.filter(ref=>matchesSource(ref,data.sources)) ?? []
  const selected = sources.find(s => s.number === picked)
    ?? external.find(s => refs.some(ref=>ref.source_index===s.number))
    ?? external.find(s => s.source.kind==='cross' || s.source.kind==='opposition')
    ?? sources.find(s => refs.some(ref=>ref.source_index===s.number))
    ?? readable[0] ?? sources[0]
  const citation = refs.find(ref=>ref.source_index===selected?.number)
  const filing = selected?.source.kind==='dart'
  const { parts, anchor } = filing ? {parts:citation ? [citation.quote] : [],anchor:0} : passages(selected?.source.text ?? '', citation)
  const page = position ?? (citation ? anchor : Math.max(0,parts.findIndex(line=>/[.!?。][”’"]?\s*$/.test(line))))
  const excerpt = parts[page]

  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(TIMEOUT.network)])
    async function check() {
      try {
        const response = await fetch('/api/v2/codex/status', { signal, cache: 'no-store' })
        const status = response.ok && await response.json()
        if (!controller.signal.aborted) setConnection({ ready: status?.ready === true, sdk: status?.sdk === true })
      } catch {
        if (!controller.signal.aborted) setConnection({ ready: false, sdk: false })
      }
    }
    void check()
    return () => controller.abort()
  }, [attempt])

  const link = selected?.source.url ?? data.article.url
  if (!claim) return null
  return <section id="compare" className="evidence-desk" aria-label="근거 대조">
    <div className="ed-columns">
      <div>
          <label>주장 대조
            <select value={claimIndex} onChange={e => {
              setClaimIndex(Number(e.target.value))
              setPicked(undefined)
              setPage(undefined)
            }}>
              {data.claims.map((item, i) => <option key={i} value={i}>{i + 1} / {data.claims.length}　{compactWon(item.text)}</option>)}
            </select>
          </label>
          <div className="ed-verdict"><strong>{claim.verdict}</strong>
            <small>{claim.evidence_indices.length ? `판정 근거 ${claim.evidence_indices.map(i => `[${i}]`).join(' ')}` : '독립 근거 미확인'}</small>
          </div>
          <h3 className="ed-claim">{compactWon(claim.text)}</h3>
          {claim.nuance.map(line=><p key={line}>{compactWon(line)}</p>)}
          {readableUrl(data.article.url) && <a href={data.article.url} target="_blank" rel="noreferrer">[1] 기사 원문 <ArrowUpRight/></a>}
      </div>
      {selected && <div>
        <label>대조 출처
          <select value={selected.number} onChange={e => {
            setPicked(Number(e.target.value))
            setPage(undefined)
          }}>
            {sources.map(({ source, number }) => <option key={number} value={number}>
              [{number}] {sourceRole(source, number, claim?.evidence_indices ?? [])} — {source.title || source.domain}
            </option>)}
          </select>
        </label>
        <div className="ed-verdict">
          <strong>{sourceRole(selected.source,selected.number,claim.evidence_indices)}</strong>
          <small>{selected.source.sitename || selected.source.domain}　{selected.source.published_at?.slice(0,10)}</small>
        </div>
        <a className="ed-title" href={link} target="_blank" rel="noreferrer">[{selected.number}] {selected.source.title || selected.source.domain} <ArrowUpRight/></a>
        {excerpt ? <>
          {citation && <div className="ed-row ed-anchor">
            <small>{page===anchor ? citationLabel[citation.role] : '인용 전후 문맥'} [{citation.source_index}] · 인용 위치: {citation.field==='title'?'제목':'본문'} {citation.start+1}–{citation.end}자</small>
            {page!==anchor && <button type="button" onClick={()=>setPage(undefined)}>인용으로 돌아가기</button>}
          </div>}
          <blockquote className="ed-passage" tabIndex={0} key={`${link}:${page}`} aria-label="선택한 발췌">{filing?compactWon(excerpt):excerpt}</blockquote>
          {!filing && <div className="ed-pages">
            <button type="button" disabled={!page} onClick={() => setPage(page - 1)}><ChevronLeft aria-hidden="true"/>이전</button>
            <small role="status">발췌 {page + 1} / {parts.length}　{Array.from(excerpt).length}자</small>
            <button type="button" disabled={page + 1 === parts.length} onClick={() => setPage(page + 1)}>다음<ChevronRight aria-hidden="true"/></button>
          </div>}
        </> : null}
      </div>}
    </div>
    {!connection?.ready ? connection && <button className="ed-offline" type="button" onClick={() => { setConnection(undefined); setAttempt(attempt + 1) }}>추가 검토 연결 확인</button>
      : selected?.source.rss_only ? <p>공개 피드 발췌는 이 기기에서만 대조합니다.</p>
      : citation?.field==='title' && page===anchor ? <p>제목 인용입니다. 검토하려면 본문 발췌를 선택하세요.</p>
      : claim && selected && excerpt && <ReviewActions
      key={JSON.stringify([claimIndex, claim.text, selected.number, link, page, excerpt])}
      selection={{ id: data.id, claim: claim.text, source_index: selected.number, url: link, excerpt }}
      sdk={connection.sdk}/>}
  </section>
}

export default function EvidenceDesk({ data }: { data: Analysis }) {
  return <Reader key={data.id} data={data}/>
}
