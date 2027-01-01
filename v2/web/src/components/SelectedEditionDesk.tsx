import { useEffect, useState } from 'react'
import { ArrowRight, ArrowUpRight, FileText, Layers, Scale } from 'lucide-react'
import { compactWon, snapshot, type Analysis, type PressItem, sourceItem } from '../api'
import { DissolveSwitch } from './EditorialMotion'
import { ObservatoryLayersPlate, OwlLedgerPlate } from './SketchPlates'
import './SelectedEditionDesk.css'

type Props = {
  openSample: (input: string) => void
  onCompare?: (query: string, items: PressItem[]) => void
}

type PreviewTab = 'brief' | 'numbers' | 'sources'

function cleanTitle(article: Analysis['article']) {
  const publisher = article.sitename || article.domain
  const suffix = [` | ${publisher}`, ` - ${publisher}`].find(end => article.title.endsWith(end))
  return suffix ? article.title.slice(0, -suffix.length) : article.title
}

function shortTabName(article: Analysis['article'], index: number) {
  const publisher = (article.sitename || article.domain || `기사 ${index + 1}`).split('.')[0]
  const raw = cleanTitle(article).replace(/['"‘’“”[\]()]/g, '').trim()
  const keyword = raw.split(/[\s,·…:]+/).filter(w => w.length >= 2).slice(0, 2).join(' ')
  return {
    label: keyword || publisher,
    file: `0${index + 1}.md`,
    publisher,
  }
}

function confirmedCount(item: Analysis) {
  return item.claims.filter(c => c.verdict === '사실' && c.citations?.some(r => r.role === 'filing')).length
}

function stripRefs(text: string) {
  return text.replace(/\s*\[\d+(?:\s*,\s*\d+)*\]/g, '').trim()
}

function summaryLead(item: Analysis) {
  const easy = item.summary?.easy?.map(stripRefs).filter(Boolean) || []
  if (easy.length >= 2) return easy.slice(0, 2)
  if (easy.length === 1) return easy
  const meaning = item.story?.one_line_meaning
  return meaning ? [stripRefs(meaning)] : ['기사의 핵심 주장과 출처를 원문·공시 기준으로 요약해 대조합니다.']
}

function MiniPreview({ item, tab, setTab, onOpen }: {
  item: Analysis
  tab: PreviewTab
  setTab: (next: PreviewTab) => void
  onOpen: () => void
}) {
  const publisher = item.article.sitename || item.article.domain
  const heroes = (item.story?.hero_numbers || []).slice(0, 3)
  const topClaims = item.claims.slice(0, 3)
  const topSources = item.sources.slice(0, 4)
  const verified = confirmedCount(item)
  const focalNumber = heroes[0]?.value ? compactWon(heroes[0].value) : `${item.sources.length}곳`
  const focalLabel = heroes[0]?.label || '대조한 원문·공시 출처'

  return <div className="sed-preview-shell">
    <div className="sed-preview-chrome">
      <div className="sed-dots" aria-hidden="true"><i/><i/><i/></div>
      <span className="sed-preview-url">{`mangroo://briefing/${item.id.slice(0, 8)}`}</span>
      <div className="sed-preview-tabs" role="tablist" aria-label="미리보기 보기 전환">
        <button type="button" role="tab" aria-selected={tab === 'brief'} onClick={() => setTab('brief')}>요약</button>
        <button type="button" role="tab" aria-selected={tab === 'numbers'} onClick={() => setTab('numbers')}>수치</button>
        <button type="button" role="tab" aria-selected={tab === 'sources'} onClick={() => setTab('sources')}>출처</button>
      </div>
    </div>

    <DissolveSwitch activeKey={`${item.id}-${tab}`} className="sed-preview-stage">
      {tab === 'brief' && <div className="sed-mini-canvas">
        <div className="sed-mini-top">
          <span className="sed-mini-badge"><FileText aria-hidden="true"/> {publisher}</span>
          <span className="sed-mini-stat-pill">공시 확인 {verified} / 주장 {item.claims.length}</span>
        </div>
        <div className="sed-mini-hero">
          <strong>{focalNumber}</strong>
          <span>{focalLabel}</span>
        </div>
        <div className="sed-mini-cards">
          {topClaims.map((claim, idx) => (
            <div key={idx} className="sed-mini-card">
              <b>{`0${idx + 1}`}</b>
              <span>{compactWon(claim.text)}</span>
            </div>
          ))}
        </div>
        <div className="sed-mini-sketch" aria-hidden="true">
          <ObservatoryLayersPlate/>
        </div>
      </div>}

      {tab === 'numbers' && <div className="sed-mini-canvas">
        <div className="sed-mini-top">
          <span className="sed-mini-badge"><Scale aria-hidden="true"/> 핵심 수치 프리뷰</span>
          <span className="sed-mini-stat-pill">{item.article.published_at.slice(0, 10)}</span>
        </div>
        {heroes.length > 0 ? <dl className="sed-mini-metrics">
          {heroes.map((h, i) => (
            <div key={i}>
              <dt>{h.label}</dt>
              <dd>{compactWon(h.value)}</dd>
              {h.delta_note && <small>{compactWon(h.delta_note)}</small>}
            </div>
          ))}
        </dl> : <div className="sed-mini-hero">
          <strong>{item.claims.length}건</strong>
          <span>기사에서 추출해 원문과 대조한 핵심 주장</span>
        </div>}
        <div className="sed-mini-sketch" aria-hidden="true">
          <OwlLedgerPlate/>
        </div>
      </div>}

      {tab === 'sources' && <div className="sed-mini-canvas">
        <div className="sed-mini-top">
          <span className="sed-mini-badge"><Layers aria-hidden="true"/> 출처 {item.sources.length}곳</span>
          <span className="sed-mini-stat-pill">원문·교차·공시</span>
        </div>
        <ul className="sed-mini-sources">
          {topSources.map((src, i) => (
            <li key={src.url || i}>
              <b>{`[${i + 1}]`}</b>
              <span>{src.sitename || src.domain}</span>
              <em>{src.title}</em>
            </li>
          ))}
        </ul>
      </div>}
    </DissolveSwitch>

    <div className="sed-preview-foot">
      <span>{'// live preview · 원문·공시 저장본 기준'}</span>
      <button type="button" className="sed-preview-open" onClick={onOpen}>
        전체 화면으로 열기 <ArrowUpRight aria-hidden="true"/>
      </button>
    </div>
  </div>
}

export default function SelectedEditionDesk({ openSample, onCompare }: Props) {
  const [articles, setArticles] = useState<Analysis[] | null>(null)
  const [activeIndex, setActiveIndex] = useState(0)
  const [previewTab, setPreviewTab] = useState<PreviewTab>('brief')

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    snapshot(signal).then(({ analyses }) => {
      if (!signal.aborted) setArticles(analyses)
    }).catch(() => {
      if (!signal.aborted) setArticles([])
    })
    return () => controller.abort()
  }, [])

  const active = articles && articles.length ? articles[Math.min(activeIndex, articles.length - 1)] : null

  return <section className="home-shelf sed-section" aria-labelledby="sample-title">
    <div className="sed-header">
      <div>
        <span className="mono-kicker">{'// selected briefing'}</span>
        <h2 id="sample-title">심층 독해 <em>브리핑.</em></h2>
      </div>
      <span className="sed-header-note">{'// 기사당 한 장 요약 · 우측 실시간 프리뷰'}</span>
    </div>

    {articles === null ? (
      <p role="status">예시 기사를 불러오고 있습니다.</p>
    ) : !articles.length ? (
      <p role="status">저장된 예시 기사를 불러올 수 없습니다.</p>
    ) : <>
      <div className="sed-window">
        <div className="sed-tabs" role="tablist" aria-label="선별 기사 선택">
          {articles.map((item, idx) => {
            const tab = shortTabName(item.article, idx)
            const selected = idx === activeIndex
            return <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={selected}
              className="sed-tab"
              onClick={() => { setActiveIndex(idx); setPreviewTab('brief') }}
            >
              <span className="sed-tab-dot" aria-hidden="true"/>
              <strong>{tab.label}</strong>
              <small>{tab.file}</small>
            </button>
          })}
        </div>

        {active && <div className="sed-split">
          <div className="sed-summary-pane">
            <DissolveSwitch activeKey={active.id} className="sed-lines">
              <div className="sed-line">
                <span className="sed-ln" aria-hidden="true">1</span>
                <span className="sed-comment">{'// 이 기사는 어떤 얘기인가'}</span>
              </div>
              <div className="sed-line">
                <span className="sed-ln" aria-hidden="true">2</span>
                <h3 className="sed-headline">{cleanTitle(active.article)}</h3>
              </div>
              <div className="sed-line">
                <span className="sed-ln" aria-hidden="true">3</span>
                <p className="sed-meta-line">
                  <b>{`# ${active.article.sitename || active.article.domain}`}</b>
                  <span>{`· ${active.article.published_at.slice(0, 10)}`}</span>
                  {active.story?.one_line_meaning && <em>{` — ${compactWon(active.story.one_line_meaning)}`}</em>}
                </p>
              </div>
              <div className="sed-line">
                <span className="sed-ln" aria-hidden="true">4</span>
                <div className="sed-body-copy">
                  {summaryLead(active).map((sentence, idx) => (
                    <p key={idx}>{compactWon(sentence)}</p>
                  ))}
                </div>
              </div>
              <div className="sed-line">
                <span className="sed-ln" aria-hidden="true">5</span>
                <dl className="sed-facts">
                  <div><dt>주장</dt><dd>{active.claims.length}건 추출</dd></div>
                  <div><dt>출처</dt><dd>{active.sources.length}곳 대조</dd></div>
                  <div><dt>공시</dt><dd>{confirmedCount(active)}건 수치 일치</dd></div>
                </dl>
              </div>
              <div className="sed-line sed-line-actions">
                <span className="sed-ln" aria-hidden="true">6</span>
                <div className="sed-cta-row">
                  <button type="button" className="sed-primary" onClick={() => openSample(active.input)}>
                    기사 해부 열기 <ArrowRight aria-hidden="true"/>
                  </button>
                  {onCompare && <button type="button" className="sed-secondary" onClick={() => onCompare(cleanTitle(active.article).slice(0, 40), [sourceItem(active.article)])}>
                    보도 비교
                  </button>}
                </div>
              </div>
            </DissolveSwitch>
          </div>

          <div className="sed-preview-pane">
            <span className="sed-pane-kicker">{'// preview'}</span>
            <MiniPreview
              item={active}
              tab={previewTab}
              setTab={setPreviewTab}
              onOpen={() => openSample(active.input)}
            />
          </div>
        </div>}
      </div>

      <ol className="sed-index" aria-label="저장 기사 바로 열기">
        {articles.map(({ article, claims, sources, id, input }, i) => {
          const publisher = article.sitename || article.domain
          const date = article.published_at.slice(0, 10)
          return <li key={id} data-active={i === activeIndex ? 'true' : undefined}>
            <button
              type="button"
              className="home-story"
              onMouseEnter={() => setActiveIndex(i)}
              onFocus={() => setActiveIndex(i)}
              onClick={() => openSample(input)}
            >
              <span className="home-number" aria-hidden="true">[{i + 1}]</span>
              <span className="home-byline">{publisher}<time dateTime={date}>{date.replaceAll('-', '.')}</time></span>
              <strong>{cleanTitle(article)}</strong>
              <span className="home-counts">주장 {claims.length}개 <span>출처 {sources.length}개</span></span>
              <ArrowRight aria-hidden="true"/>
            </button>
          </li>
        })}
      </ol>
    </>}
  </section>
}
