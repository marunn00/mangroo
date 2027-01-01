import { lazy, Suspense, useEffect, useEffectEvent, useRef, useState } from 'react'
import { toast, Toaster } from 'sonner'
import { analyze, checkedAudit, samples, snapshot, sourceItem, TIMEOUT, type Analysis, type Progress, type Recent, type PressItem, type Mode } from './api'
import SearchHeader from './components/SearchHeader'
import SourcesStrip from './components/SourcesStrip'
import CitationReader from './components/CitationReader'
import VisualHero from './components/VisualHero'
import WikiRabbitHole from './components/WikiRabbitHole'
import BetterAlternatives from './components/BetterAlternatives'
import FollowupThread from './components/FollowupThread'
import { Archive, LibraryPage, SaveArticle, useLibrary, type Saved } from './components/Library'
import { ReadingGuide, Assistant } from './components/ReadingGuide'
import { PressDesk, FrontPage, RelatedPress } from './components/PressDesk'
import type { JournalSeed } from './components/PressJournal'

import FocusEdition from './components/FocusEdition'

const Journal = lazy(()=>import('./components/PressJournal'))
const ScrollyStory = lazy(() => import('./components/ScrollyStory'))
const SourceAuditBoard = lazy(() => import('./components/viz/SourceAuditBoard'))
const StormDialog = lazy(() => import('./components/StormDialog'))
const ClaimEdition = lazy(()=>import('./components/ClaimEdition'))
const pages = [['front','첫 면'],['home','분석'],['claim','논리 심문'],['press','비교'],['folders','보관함']] as const
type Page = typeof pages[number][0] | 'news' | 'journal' | 'assistant'

export default function App() {
  const desk = useLibrary()
  const [page,setPage] = useState<Page>('front')
  const [seed,setSeed] = useState<JournalSeed>()
  const [comparison,setComparison] = useState<{query:string;items:PressItem[];semantic?:boolean}>({query:'',items:[]})
  const [progress,setProgress] = useState<Progress>({})
  const [result,setResult] = useState<Analysis>()
  const [history,setHistory] = useState<Recent[]>([])
  const [error,setError] = useState('')
  const [trail,setTrail] = useState<Recent[]>([])
  const [selected,highlight] = useState<number[]>([])
  const [filter,filterSources] = useState<number[]>([])
  const active = useRef<AbortController | null>(null)
  const last = useRef<{data:Analysis;path:Recent[];offline:boolean}|null>(null)
  const [params] = useState(()=>new URLSearchParams(location.search))
  const openInitial = useEffectEvent(openSaved)
  useEffect(() => {
    const key = params.get('sample') || params.get('read')
    if (key && /^[a-f0-9]{64}$/.test(key)) void openInitial({id:key,sample:!!params.get('sample')})
  },[params])
  useEffect(() => {
    const abort = new AbortController()
    fetch('/api/v2/history',{signal:AbortSignal.any([abort.signal,AbortSignal.timeout(TIMEOUT.network)])})
      .then(r => r.json()).then(rows => {
        if (!abort.signal.aborted && Array.isArray(rows)) {
          setHistory(old => [...old,...rows.filter(row => !old.some(item => item.id===row.id))].slice(0,30))
        }
      }).catch(() => {})
    return () => { abort.abort(); active.current?.abort() }
  }, [])

  function restore() {
    active.current?.abort()
    active.current = null
    const prior = last.current
    setResult(prior?.data)
    setProgress(prior ? {...prior.data, offline:prior.offline} : {})
    setTrail(prior?.path ?? [])
  }

  function navigate(next:Page) {
    if (active.current) restore()
    if (next==='journal') setSeed(undefined)
    if (next==='home' && (!last.current || last.current.data.mode==='claim')) return void search(samples[0][1],[],true)
    if ((next==='news' || next==='folders') && !desk.busy) void desk.load()
    setPage(next)
    window.scrollTo(0,0)
  }

  function compare(query:string,items:PressItem[]=[],semantic=false) {
    setComparison({query:query.slice(0,180),items,semantic})
    navigate('press')
  }

  function record(entry:JournalSeed) {
    navigate('journal')
    setSeed(entry)
  }

  function read(input:string) {
    if (result?.article.url===input) return setPage('home')
    void search(input,[],samples.some(([,url])=>url===input))
  }

  async function openSaved(item:Pick<Saved,'id'|'sample'>) {
    await search(item.id,[],item.sample,true)
  }

  async function search(input:string, path:Recent[] = [], saved = false, byId = false, target:Page='home', section?:'#story', mode:Mode='article') {
    active.current?.abort()
    setPage(input ? mode==='claim'?'claim':'home' : 'front')
    if (location.search || location.hash) window.history.replaceState(null,'',location.pathname)
    highlight([])
    filterSources([])
    setError('')
    setResult(undefined)
    setTrail(path)
    window.scrollTo(0,0)
    if (!input) {
      active.current = null
      last.current = null
      return setProgress({})
    }
    const controller = new AbortController()
    active.current = controller
    const signal = AbortSignal.any([controller.signal,AbortSignal.timeout(TIMEOUT.analysis)])
    setProgress({mode,input:byId?'저장한 기사':input,stage:saved || byId ? '저장본 열기' : mode==='claim'?'근거와 반증 수집':'원문 읽기'})
    try {
      let data:Analysis | undefined
      if (byId && !saved) {
        const response = await fetch(`/api/v2/library/read/${input}`,{signal:AbortSignal.any([signal,AbortSignal.timeout(TIMEOUT.network)])})
        if (!response.ok) throw new RangeError('이 기기에서 해당 분석을 찾지 못했습니다.')
        data = await response.json()
      } else if (!saved) {
        try {
          data = await analyze(input, signal, part => {
            if (!signal.aborted) setProgress(prev => ({...prev,...part,token:(prev.token||'')+(part.token||'')}))
          },mode)
        } catch (reason) {
          if (controller.signal.aborted || reason instanceof RangeError) throw reason
        }
      }
      const offline = !data || !!data.saved_example
      if (!data) {
        const book = await snapshot(controller.signal)
        data = [...book.analyses,...book.claim_examples ?? []].find(item => byId ? item.id===input :
          (item.mode ?? 'article')===mode && (item.input===input || item.article.url===input))
      }
      if (!data) throw Error()
      if (data.mode==='claim') await checkedAudit(data)
      if (controller.signal.aborted) return
      last.current = {data,path,offline}
      if (section==='#story') window.history.replaceState(null,'',section)
      setPage(data.mode==='claim'?'claim':target)
      setResult(data)
      setProgress({...data,offline})
      const recent = {id:data.id,title:data.article.title,input:data.input,mode:data.mode}
      setHistory(old => [recent,...old.filter(item => item.id!==recent.id)].slice(0,30))
    } catch (reason) {
      if (controller.signal.aborted) return
      restore()
      setPage(page)
      const message = reason instanceof RangeError ? reason.message : saved ? '예시 저장본을 열 수 없습니다.' : '서버와 연결되지 않고 일치하는 저장본도 없습니다. 잠시 후 다시 시도해 주세요.'
      setError(message)
      toast.error(message)
    } finally {
      if (active.current===controller) active.current = null
    }
  }

  const analysis=result && {id:result.id,sample:!!progress.offline}
  const article=result && {...sourceItem(result.article),analysis}
  return <>
    <SearchHeader input={page==='home'?progress.input:undefined} search={(input,mode)=>search(input,[],false,false,'home',undefined,mode)} openSample={(input,mode)=>search(input,[],true,false,'home',undefined,mode)} onCompare={compare}
      onSelectInstrument={target=>{
        if (target==='press') navigate('press')
        else if (target==='claim') navigate('claim')
        else navigate('home')
      }}
      history={history} error={error}
      claim={page==='claim'} composing={page==='claim' && progress.mode!=='claim'}
      home={page==='front'||(page==='home'&&!progress.input)} archive={<Archive desk={desk}/>} front={<FrontPage onCompare={compare} onRead={url=>search(url,[],true,false,'home','#story')} onJournal={record}/>}
      storm={<Suspense fallback={null}><StormDialog key={result?.id} data={page==='front'?undefined:result} offline={page==='front'||!result||!!progress.offline}/></Suspense>}>
      <div className="editions">
        {pages.map(([key,label])=><button key={key} aria-current={page===key?'page':undefined} onClick={()=>navigate(key)}>{label}</button>)}
      </div>
    </SearchHeader>
    {['folders','journal','news','assistant'].includes(page) && <nav className="library-links" aria-label="보관함 도구">
      {([['folders','폴더'],['journal','저널'],['news','뒷소식'],['assistant','AI 도우미']] as const).map(([key,label])=>
        <button key={key} aria-current={page===key?'page':undefined} onClick={()=>navigate(key)}>{label}</button>)}
    </nav>}
    {page==='press' && <div className="mist-arrive"><PressDesk selection={comparison} select={setComparison} onJournal={record} onRead={read}/></div>}
    {page==='journal' && <div className="mist-arrive"><Suspense fallback={<p role="status">저널을 여는 중입니다.</p>}><Journal seed={seed} onRead={source=>source.analysis?openSaved(source.analysis):read(source.url)} onCompare={entry=>{
      const sources=entry.related?[entry,entry.related]:[entry]
      compare(entry.title,sources.map(({title,url,publisher,date,quote,analysis})=>({title,url,publisher,date,excerpt:quote,analysis})),true)
    }}/></Suspense></div>}
    {(page==='news'||page==='folders') && <div className="mist-arrive"><LibraryPage desk={desk} news={page==='news'} read={openSaved} home={()=>navigate('home')} analyze={search}/></div>}
    {page==='assistant' && <div className="mist-arrive"><Assistant result={result} offline={!!progress.offline} folders={desk.library?.folders || []}
      read={item=>search(item.id,[],item.sample,true,'assistant')} example={url=>search(url,[],true,false,'assistant')} home={()=>navigate('home')}/></div>}
    {page==='claim' && result?.mode==='claim' && <main className="page mist-arrive">
      <Suspense fallback={<p role="status">근거를 펼치고 있습니다.</p>}>
        <ClaimEdition key={result.id} data={result} offline={!!progress.offline}/>
      </Suspense>
    </main>}
    {(page==='home' || (page==='claim' && progress.mode==='claim' && !result)) && progress.input && <main className="page mist-arrive">
      {result && article ? <Suspense fallback={<p role="status">화면을 준비하고 있습니다.</p>}>
        <FocusEdition key={result.id} data={result} onCompare={query=>compare(query,[{...article,excerpt:query}],true)}
          onJournal={quote=>record({...article,quote})} actions={<SaveArticle desk={desk} data={result} sample={!!progress.offline}/>}>
        <VisualHero data={result}/>
        <ReadingGuide data={result} filter={filter} charts={
          <ScrollyStory data={result} filter={filterSources} picked={filter} selected={selected} explore={query => search(query,[...trail,{input:result.input,id:result.id,title:result.article.title}])}/>
        } reading={<>
          {filter.length>0 && <div className="chart-links"><a href="#audit">선택한 출처 {filter.length}건 점검</a><button onClick={() => filterSources([])}>선택 해제</button></div>}
          <BetterAlternatives data={result} filter={filter}/>
          <div className="columns">
            <div>
              <WikiRabbitHole data={result} trail={trail} search={search}/>
              <CitationReader data={result}/>
            </div>
            <div>
              <RelatedPress article={article} sources={result.sources} onCompare={compare}/>
              <div id="questions"><FollowupThread key={result.id} data={result} offline={!!progress.offline}/></div>
            </div>
          </div>
          <SourcesStrip progress={progress}/>
          {result.viz && <SourceAuditBoard audit={result.viz.source_audit} highlight={highlight} filter={filter} clear={() => filterSources([])}/>}
        </>}/>
        </FocusEdition>
      </Suspense> : <><SourcesStrip progress={progress}/><div className="columns waiting" aria-busy="true">
        <div><h1>{progress.article?.title || progress.input.slice(0,100)}</h1>
          {progress.summary?.easy.map(item => <p key={item}>{item}</p>)}
          {!progress.summary && progress.token && <p className="tokens">{progress.token}</p>}
          <button onClick={()=>{restore();setPage(last.current ? last.current.data.mode==='claim'?'claim':'home':'front')}}>분석 중지</button>
          <i/><i/><i/></div><div><h2>주장과 근거를 살펴보고 있습니다</h2><i/><i/><i/></div>
      </div></>}
    </main>}
    <Toaster position="bottom-center" richColors duration={TIMEOUT.undo}/>
  </>
}
