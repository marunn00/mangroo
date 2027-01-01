import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { ArrowLeft, ArrowRight, ArrowUpRight, Check, NotebookPen, RefreshCw, Search, X } from 'lucide-react'
import { samples, snapshot, sourceItem, TIMEOUT, type Source, type PressItem } from '../api'
import type { JournalSeed } from './PressJournal'
import { CompassBarometerPlate, JanusPlate } from './SketchPlates'
import './PressDesk.css'

type Hit = PressItem & {reason?:string}
type Edition = {items:Hit[]; total:number; matched:number; indexed?:number}
type Selection = {query:string; items:PressItem[]; semantic?:boolean}
type Actions = {onRead:(url:string)=>void; onJournal:(seed:JournalSeed)=>void}

function clipping({excerpt,...source}:PressItem) {
  return {...source,quote:excerpt || source.title}
}

function usePress(query:string,limit:number,semantic=false,front=false) {
  const [data,setData] = useState<{key:string;edition?:Edition;notice:string}>()
  const [refreshing,setRefreshing] = useState(false)
  const key=new URLSearchParams({q:query,limit:String(limit),semantic:String(semantic),front:String(front)}).toString()
  const current = useRef<AbortController|null>(null)
  const load=useCallback((refresh=false)=>{
    current.current?.abort()
    const request = new AbortController()
    current.current=request
    fetchEdition(key,semantic,refresh,request.signal).then(result=>{
      if(request.signal.aborted) return
      setData({key,...result})
      setRefreshing(false)
    })
  },[key,semantic])
  useEffect(()=>{
    load()
    return ()=>current.current?.abort()
  },[load])
  const ready=data?.key===key
  return {edition:ready?data.edition:undefined,notice:ready?data.notice:'',busy:refreshing?'수집 중':ready?'':'검색 중',load:()=>{setRefreshing(true);load(true)}}
}

async function fetchEdition(key:string,semantic:boolean,refresh:boolean,signal:AbortSignal) {
    let notice=''
    try {
      if(refresh) {
        try {
          const r=await fetch('/api/v2/press/refresh',{method:'POST',signal:AbortSignal.any([signal,AbortSignal.timeout(30000)])})
          if(!r.ok) throw Error()
        } catch {
          if(signal.aborted) return {notice}
          notice='갱신 여부를 확인할 수 없어 저장된 목록을 다시 읽었습니다.'
        }
      }
      const response=await fetch(`/api/v2/press?${key}`,{cache:'no-store',mode:'same-origin',redirect:'error',signal:AbortSignal.any([signal,AbortSignal.timeout(semantic?11000:TIMEOUT.network)])})
      if(!response.ok) throw Error()
      const edition:Edition=await response.json()
      return {edition,notice}
    } catch {
      return {notice:'보도 목록을 불러오지 못했습니다. 저장된 특집은 계속 읽을 수 있습니다.'}
    }
}

function coverPair(sources:Source[]) {
  const first=sources.find(s=>s.url===samples[0][1])
  const second=sources.find(s=>s.domain==='segye.com' && s.title.includes('배터리·조선'))
  const a=first?.text.match(/배터리와 조선[^\n.]*대체로 맑음[^\n.]*\./)?.[0]
  const b=second?.text.match(/11개 업종 중 ‘맑음’[^.]*\. 배터리[^.]*\./)?.[0]
  return first && second && a && b ? [{...sourceItem(first),excerpt:a},{...sourceItem(second),publisher:'세계일보',excerpt:b}] : []
}

const BOTH_VISIBLE = '(max-width: 640px)'

function prefersBoth() {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(BOTH_VISIBLE).matches
}

function headlineOf(title:string) {
  return title.split(' | ')[0]
}

function dayStamp(date:string) {
  const iso = date.slice(0,10)
  return {iso, label:iso.replaceAll('-','.')}
}

export function FrontPage({onRead,onCompare,onJournal}:Actions & {onCompare:(query:string,items?:PressItem[])=>void}) {
  const {edition,notice,busy}=usePress('',5,false,true)
  const [pair,setPair]=useState<PressItem[]>([])
  const [covers,setCovers]=useState<PressItem[]>([])
  const [proof,showProof]=useState(false)
  const [term,setTerm]=useState('')
  const [selected,setSelected]=useState(0)
  const [leave,setLeave]=useState<{index:number;dir:'next'|'prev'}|null>(null)
  const [bothVisible,setBothVisible]=useState(prefersBoth)
  const selectedRef = useRef(0)
  const returnFocus = useRef(false)
  useEffect(()=>{
    const request=new AbortController()
    snapshot(request.signal).then(data=>{
      const issue=data.analyses.find(a=>a.article.url===samples[0][1])
      if(issue && !request.signal.aborted) {
        setPair(coverPair(issue.sources))
        setCovers(data.analyses.map(row=>sourceItem(row.article)))
      }
    }).catch(()=>{})
    return ()=>request.abort()
  },[])
  useEffect(()=>{
    if(typeof window.matchMedia!=='function') return
    const query=window.matchMedia(BOTH_VISIBLE)
    const sync=()=>{
      setBothVisible(query.matches)
      if(query.matches) setLeave(null)
    }
    sync()
    query.addEventListener('change',sync)
    return ()=>query.removeEventListener('change',sync)
  },[])
  useEffect(()=>{
    if(!returnFocus.current || bothVisible) return
    returnFocus.current=false
    document.querySelector<HTMLElement>('[data-press=stage] [data-selected=true] [data-press=out]')?.focus()
  },[selected,bothVisible])
  function flip(direction:1|-1) {
    if(pair.length!==2) return
    const from=selectedRef.current
    const next=(from+direction+2)%2
    const focused=document.activeElement instanceof HTMLElement && !!document.activeElement.closest(`[data-press=clip][data-source="${from+1}"]`)
    selectedRef.current=next
    returnFocus.current=focused && !bothVisible
    setSelected(next)
    if(bothVisible || (typeof window.matchMedia==='function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches)) {
      setLeave(null)
      return
    }
    setLeave({index:from,dir:direction>0?'next':'prev'})
  }
  function onStageKey(e:KeyboardEvent<HTMLDivElement>) {
    if(e.key==='ArrowRight') { e.preventDefault(); flip(1) }
    if(e.key==='ArrowLeft') { e.preventDefault(); flip(-1) }
  }
  const topics=edition?.items.length?edition.items:covers
  const chosen=pair[selected]
  const chosenDay=chosen?dayStamp(chosen.date):undefined
  return <section className="press-front" data-press="front">
    <div className="press-feature">
      <div className="press-lead" data-press="lead">
        {pair.length===2 ? <>
          <div className="press-kicker"><b>{'// 제목 대조 특집'}</b><time dateTime={dayStamp(pair[0].date).iso}>{dayStamp(pair[0].date).label}</time></div>
          <h2 id="press-feature-title"><em>‘맑음’</em>은 한 업종일까,<br/>세 업종일까?</h2>
          <div className="press-actions">
            <button type="button" className="press-primary" data-press="proof" aria-expanded={proof} aria-controls="press-stack" onClick={()=>showProof(!proof)}>{proof?'본문 접기':'본문에서 확인'} <ArrowRight/></button>
            <button type="button" data-press="compare" onClick={()=>onCompare('반도체',pair)}>두 기사 비교</button>
            <button type="button" data-press="chart" onClick={()=>onRead(pair[0].url)}>도표로 읽기</button>
            {proof && <button type="button" data-press="journal" onClick={()=>onJournal({...clipping(pair[0]),related:clipping(pair[1])})}><NotebookPen/>저널에 쓰기</button>}
          </div>
          {proof && <p className="press-note mist-arrive">두 본문 모두 배터리와 조선은 ‘대체로 맑음’으로 분류합니다. 같은 대한상의 전망을 인용한 보도라서 독립된 두 예측은 아닙니다.</p>}
        </> : <>
          <div className="press-kicker"><b>{'// 제목 대조 특집'}</b></div>
          <h2 id="press-feature-title">한 사건을 다룬<br/>두 기사를 고르세요.</h2>
          <div className="press-actions">
            <button type="button" className="press-primary" data-press="compare" onClick={()=>onCompare('')}>기사 비교 열기 <ArrowRight/></button>
          </div>
        </>}
      </div>
      <div className="press-stage" data-press="stage" data-turn={leave?.dir ?? 'idle'} onKeyDown={onStageKey}>
        {pair.length===2 ? <>
          <div className="press-stack" id="press-stack" aria-labelledby="press-feature-title">
            {pair.map((item,index)=>{
              const day=dayStamp(item.date)
              const active=index===selected
              const showLink=active || bothVisible
              return <article key={item.url} className="press-clip" data-press="clip" data-source={index+1} data-selected={active?'true':'false'} data-layer={active?'front':'back'} data-leave={leave?.index===index?leave.dir:undefined} aria-current={active?'true':undefined} inert={!bothVisible && !active} onAnimationEnd={event=>{
                if(event.target!==event.currentTarget) return
                setLeave(current=>current?.index===index?null:current)
              }}>
                <div className="press-clip-top">
                  <span className="press-no">{`// 보도 ${String(index+1).padStart(2,'0')} / 02`}</span>
                  <b>{item.publisher}</b>
                  <time dateTime={day.iso}>{day.label}</time>
                </div>
                <h3>{headlineOf(item.title)}</h3>
                {proof && <blockquote className="mist-arrive">{item.excerpt}</blockquote>}
                <div className="press-clip-foot">
                  {showLink ? <a data-press="out" href={item.url} target="_blank" rel="noreferrer" aria-label={`${item.publisher} 원문, 새 창`}>원문 <ArrowUpRight aria-hidden="true"/></a> : <span/>}
                  <span className="press-seal" aria-hidden="true">{String(index+1).padStart(2,'0')}</span>
                </div>
                {index===0 && <CompassBarometerPlate/>}
              </article>
            })}
          </div>
          <div className="press-flip-row">
            <div className="press-flip" role="group" aria-label="기사 넘기기">
              <button type="button" data-press="prev" aria-label="이전 기사" onClick={()=>flip(-1)}><ArrowLeft/></button>
              <button type="button" data-press="next" aria-label="다음 기사" onClick={()=>flip(1)}><ArrowRight/></button>
            </div>
            <span className="press-flip-hint">{'// 앞장을 넘겨 두 보도 대조'}</span>
          </div>
          <p className="press-selected" data-press="selected" aria-live="polite">선택 {String(selected+1).padStart(2,'0')} {chosen?.publisher} <time dateTime={chosenDay?.iso}>{chosenDay?.label}</time></p>
        </> : <article className="press-clip" data-press="clip" data-selected="false" data-layer="front">
          <p>저장된 대조 두 기사를 아직 맞추지 못했습니다.</p>
          <JanusPlate/>
        </article>}
      </div>
    </div>
    <section className="press-topics" data-press="topics" aria-labelledby="press-topics-title">
      <div className="press-topics-bar">
        <div className="press-meta"><h2 id="press-topics-title">주제별 보도</h2><small>{edition?.total ? `비교 후보 ${edition.total.toLocaleString()}건` : '저장 특집'}</small></div>
        <form onSubmit={e=>{e.preventDefault();onCompare(term.trim())}} className="press-find" data-press="search">
          <input aria-label="수집 기사 검색" placeholder="주제나 문구로 기사 찾기" maxLength={100} value={term} onChange={e=>setTerm(e.target.value)}/>
          <button aria-label="비교 자료 검색"><Search/></button>
        </form>
        <button type="button" className="press-more" onClick={()=>onCompare('')}>선별 이유와 전체 보도 보기 <ArrowRight/></button>
      </div>
      <p role="status">{busy || notice}</p>
      <div className="press-rail">
        {topics.map(item=><button type="button" className="press-wire" data-press="topic" key={item.url} onClick={()=>onCompare('',[item])}>
          <small>{item.publisher} <time dateTime={item.date.slice(0,10)}>{item.date.slice(0,10)}</time></small>
          {item.title}
        </button>)}
      </div>
    </section>
  </section>
}

function Reason({item}:{item:Hit}) {
  return item.reason && <details className="press-reason"><summary>선별 이유</summary>{item.reason}</details>
}

export function RelatedPress({article,sources,onCompare}:{article:PressItem;sources:Source[];onCompare:(query:string,items:PressItem[],semantic:boolean)=>void}) {
  const query=(article.title.trim() || article.excerpt.trim()).slice(0,180)
  const {edition,busy,notice}=usePress(query,30,true)
  const cited=new Set([article.url,...sources.map(source=>source.url)])
  const hits=edition?.items.filter(item=>!cited.has(item.url)).slice(0,5)
  const original={...article,excerpt:article.excerpt.trim().split('\n')[0]}
  if (!hits?.length) return null
  return <section id="related" className="press-related" aria-labelledby="related-title">
    <div className="press-meta"><h2 id="related-title">선별 보도</h2>
      <button onClick={()=>onCompare(query,[original],true)}>다른 보도 찾기 <ArrowRight/></button>
    </div>
    <small>기사의 인용 출처를 제외한 관련 보도입니다. 제목을 눌러 읽던 기사와 비교하세요.</small>
    <p role="status">{busy || notice || (edition && !hits?.length?'관련 보도를 찾지 못했습니다.':'')}</p>
    {hits?.map(item=><div key={item.url}>
      <button className="press-wire" onClick={()=>onCompare(query,[original,item],true)}>
        <small>{item.publisher} <time>{item.date.slice(0,10)}</time></small>{item.title}
      </button>
      <Reason item={item}/>
    </div>)}
  </section>
}

function phrasePattern(term:string) {
  const start=/^\d/.test(term)?'(?<!\\d|\\d[.,])':''
  const end=/%$/.test(term)?'(?![pP])':/\d$/.test(term)?'(?!\\d|[.,]\\d)':''
  return new RegExp(`${start}(${term.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')})${end}`)
}

function Highlight({text,pattern}:{text:string;pattern?:RegExp}) {
  if(!pattern) return text
  return text.split(pattern).map((part,i)=>i%2?<mark key={i}>{part}</mark>:part)
}

function figures(item:PressItem) {
  return [...new Set(`${item.title}\n${item.excerpt}`.match(/\d[\d,]*(?:\.\d+)?(?:천\d+)?\s*(?:조원|억원|억달러|만원|달러|원|%p?|배|위|개|명|년|개월|건|톤)/g) || [])]
}

export function PressDesk({selection,select,onJournal,onRead}:Actions & {selection:Selection;select:(value:Selection)=>void}) {
  const {items,query,semantic}=selection
  const {edition,busy,notice,load}=usePress(query,30,semantic)
  const [term,setTerm]=useState(query)
  const [check,setCheck]=useState('')
  const [publisher,setPublisher]=useState('')
  const sources=[...new Set(edition?.items.map(row=>row.publisher))]
  const results=edition?.items.filter(row=>!publisher || row.publisher===publisher)
  const needle=check.trim()
  const pattern=needle?phrasePattern(needle):undefined
  function search(value:string) {
    setPublisher('')
    setTerm(value)
    select({...selection,query:value})
  }
  function toggle(item:PressItem) {
    const next=items.some(other=>other.url===item.url)?items.filter(other=>other.url!==item.url):[...items.slice(0,1),item]
    select({...selection,items:next})
  }
  return <main className="press-desk">
    <div className="press-meta"><h1>기사 비교</h1>
      <button disabled={!!busy} onClick={()=>{setPublisher('');load()}}><RefreshCw/>새 기사 받기</button>
    </div>
    <div className="press-grid">
      <aside>
        <form className="press-find" onSubmit={e=>{e.preventDefault();search(term.trim())}}>
          <input type="search" aria-label="기사 색인 검색" value={term} maxLength={180} onChange={e=>setTerm(e.target.value)} placeholder="제목이나 발췌 검색"/>
          <button aria-label="검색 실행"><Search/></button>
        </form>
        <label className="press-mode"><input type="checkbox" checked={!!semantic} onChange={e=>{setPublisher('');select({...selection,semantic:e.target.checked,query:term.trim()})}}/> 뜻이 비슷한 기사도 찾기</label>
        {semantic && !!query && edition && <small>{edition.indexed?`의미 색인 ${edition.indexed.toLocaleString()}건에서 관련 기사 추천`:'의미 색인을 사용할 수 없어 단어만 검색했습니다.'}</small>}
        <div className="press-meta">
          <small>{edition && `${edition.indexed?'단어 일치 ':''}${edition.matched.toLocaleString()}건 / ${results?.length}건 표시`}</small>
          <select aria-label="표시된 기사 매체 선택" value={publisher} onChange={e=>setPublisher(e.target.value)}>
            <option value="">전체 매체</option>{sources.map(s=><option key={s}>{s}</option>)}
          </select>
        </div>
        <p role="status">{busy || notice || (edition && !results?.length?'검색 결과가 없습니다. 검색어를 바꿔 보세요.':'')}</p>
        <div className="press-list">{results?.map(item=><div key={item.url}>
          <button className="press-wire" aria-pressed={items.some(a=>a.url===item.url)} onClick={()=>toggle(item)}>
            <small>{item.publisher} <time>{item.date.slice(0,10)}</time> {!item.excerpt && '제목만'} {items.some(a=>a.url===item.url) && <Check/>}</small>{item.title}
          </button>
          <Reason item={item}/>
        </div>)}</div>
      </aside>
      <section>
        {!items.length ? <div className="press-empty">
          <figure className="plate-frame press-empty-plate"><JanusPlate/><figcaption>Fig. 01 — 두 보도 대조 도판</figcaption></figure>
          <h2>어떤 보도를 대조할까요?</h2>
          <p>기사 제목을 눌러 첫 보도를 고르세요. 다른 검색을 해도 선택한 기사는 남습니다.</p>
        </div> : <>
          <div className="press-actions">
            <button className="press-primary" onClick={()=>onJournal({...clipping(items[0]),related:items[1]&&clipping(items[1])})}><NotebookPen/>저널에 쓰기</button>
            {items.length===2 && <button onClick={()=>select({...selection,items:[items[1],items[0]]})}>좌우 바꾸기</button>}
            <small>{items.length===2?'새로 고르면 두 번째 기사가 바뀝니다.':'목록에서 비교할 기사를 하나 더 고르세요.'}</small>
          </div>
          <form className="press-find" onSubmit={e=>{e.preventDefault();if(needle)search(needle)}}>
            <input aria-label="발췌에서 확인할 문구" placeholder="검증할 문구나 수치를 입력하세요" value={check} onChange={e=>setCheck(e.target.value)} maxLength={100}/>
            <button disabled={!needle}>다른 보도 찾기 <Search/></button>
          </form>
          <div className="press-pair">{items.map((item,i)=><article key={item.url}>
            <div className="press-meta"><b>{item.publisher}</b><time>{item.date.slice(0,10)}</time><button aria-label={`${i+1}번째 기사 빼기`} onClick={()=>toggle(item)}><X/></button></div>
            <h2><Highlight text={item.title} pattern={pattern}/></h2>
            <div className="press-numbers">{figures(item).map(n=><button key={n} aria-pressed={check===n} onClick={()=>setCheck(n)}>{n}</button>)}</div>
            {pattern && <strong role="status">{pattern.test(item.excerpt)?'발췌에 있음':pattern.test(item.title)?'제목에서만 확인':'저장 범위에서 미확인'}</strong>}
            <blockquote>{item.excerpt?<Highlight text={item.excerpt} pattern={pattern}/>:'제목만 수집된 기사입니다.'}</blockquote>
            <div className="press-actions">
              {/^https?:\/\//.test(item.url) && <><a href={item.url} target="_blank" rel="noreferrer">원문 <ArrowUpRight/></a>
              <button onClick={()=>onRead(item.url)}>심층 독해 <ArrowRight/></button></>}
            </div>
          </article>)}</div>
          <p className="press-note">표시된 제목과 발췌에서 같은 문구를 찾습니다. 같은 수치도 조사 시점과 단위가 다를 수 있습니다. 일치 여부는 사실 판정이 아닙니다.</p>
        </>}
      </section>
    </div>
  </main>
}
