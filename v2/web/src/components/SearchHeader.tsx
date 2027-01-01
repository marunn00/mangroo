import { startTransition, useEffect, useLayoutEffect, useState, ViewTransition, type ReactNode } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { Command } from 'cmdk'
import { motion, useReducedMotion, useScroll, useSpring } from 'motion/react'
import { ArrowRight, Clock3, Moon, Newspaper, Scale, Search, Sun, X, Pause, Play } from 'lucide-react'
import { Button } from './ui/button'
import { samples, snapshot, type Analysis, type Mode, type PressItem, type Recent } from '../api'
import { nightClass } from '../paper.stylex'
import './Home.css'
import Watchprint from './Watchprint'
import { CoverFrame, DissolveSwitch, IlluminateStatement } from './EditorialMotion'
import { SketchShowcase, type SketchCardAction } from './SketchPlates'
import SelectedEditionDesk from './SelectedEditionDesk'

type Props = {
  input?: string
  search: (input: string, mode: Mode) => void
  openSample: (input: string, mode?: Mode) => void
  onCompare?: (query: string, items: PressItem[]) => void
  onSelectInstrument?: (target: SketchCardAction) => void
  history: Recent[]
  error: string
  storm?: ReactNode
  home: boolean
  claim: boolean
  composing: boolean
  children: ReactNode
  archive: ReactNode
  front: ReactNode
}

function ScrollProgress() {
  const {scrollYProgress} = useScroll({trackContentSize:true})
  const spring = useSpring(scrollYProgress,{stiffness:280,damping:36})
  return <motion.div className="scroll-progress" aria-hidden="true" style={{scaleX:useReducedMotion()?scrollYProgress:spring}}/>
}

function Entry({claim,search,openSample}:Pick<Props,'claim'|'search'|'openSample'>) {
  const [mode,choose] = useState<Mode>(claim?'claim':'article')
  const [draft,setDraft] = useState('')
  const [book,setBook] = useState<Awaited<ReturnType<typeof snapshot>>>()
  const [paused,pause] = useState(false)
  const reduced = useReducedMotion()
  useEffect(()=>{
    const controller = new AbortController()
    snapshot(controller.signal).then(value=>{if(!controller.signal.aborted)setBook(value)}).catch(()=>{})
    return ()=>controller.abort()
  },[])
  const auditing = mode==='claim'
  const prompt = auditing?'검토할 주장이나 가설을 한 문장으로 적어 주세요.':'기사 주소, 본문 또는 이슈를 입력하세요.'
  const examples = book?.claim_examples ?? []
  const stories = claim ? [] : book?.analyses ?? []
  return <>
  <CoverFrame className="mast-cover" label={auditing ? 'FIG. 00 // AUDIT' : 'FIG. 00 // WATCHTOWER'}>
  <section className="mast" aria-label="분석 시작">
    <div className="dual-entry">
    <DissolveSwitch activeKey={mode}>
      <h1>
        <span><b>{auditing?'주장의 전제를':'뉴스의 행간을'}</b></span>
        <span><b>{auditing?'묻다':'읽다'}<i>.</i></b></span>
      </h1>
      <p>{auditing?'내 가설을 흔드는 반례와 근거를 나란히 살펴보세요.':'기사 속 주장과 숫자를 원문, 공시, 다른 보도와 대조하세요.'}</p>
    </DissolveSwitch>
    <div className="entry-mode">
      <button aria-pressed={!auditing} onClick={()=>choose('article')}><Newspaper/>기사·이슈 해부</button>
      <button aria-pressed={auditing} onClick={()=>choose('claim')}><Scale/>내 주장 논리 심문</button>
    </div>
    <form className="finder" onSubmit={e=>{e.preventDefault();if(draft.trim())search(draft.trim(),mode)}}>
      <textarea rows={1} aria-label={auditing?'내 주장':'해부할 기사'} value={draft} maxLength={30000} placeholder={prompt}
        onChange={e=>setDraft(e.target.value)} onKeyDown={e=>{
          if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();e.currentTarget.form?.requestSubmit()}
        }}/>
      <button disabled={!draft.trim()}>{auditing?'심문하기':'분석하기'} <ArrowRight/></button>
    </form>
    {auditing && !!examples.length && <div className="claim-examples"><b>심문 예시</b>{examples.map(({input})=>
      <button key={input} onClick={()=>openSample(input,'claim')}>{input} <ArrowRight/></button>)}</div>}
    </div>
    <Watchprint auditing={auditing} paused={paused || !stories.length}/>
  </section>
  </CoverFrame>
  {stories.length>0 && <nav className="wire" aria-label="저장된 기사 바로 읽기" data-paused={paused}>
    <strong>심층 독해</strong>
    <div className="wire-window">
      <div className="wire-track">
        {[0,1].map(copy=><div key={copy} aria-hidden={copy===1}>
          {stories.map(({id,article,input})=><button key={id} tabIndex={copy?-1:0} onClick={()=>openSample(input,'article')}>
            <small>{article.sitename || article.domain}</small>{headline(article)}
          </button>)}
        </div>)}
      </div>
    </div>
    {!reduced && <button className="wire-toggle" aria-label={paused?'움직임 재생':'움직임 일시정지'} onClick={()=>pause(value=>!value)}>
      {paused?<Play/>:<Pause/>}
    </button>}
  </nav>}
  </>
}

function headline(article:Analysis['article']) {
  const publisher = article.sitename || article.domain
  const suffix = [` | ${publisher}`,` - ${publisher}`].find(end => article.title.endsWith(end))
  return suffix ? article.title.slice(0,-suffix.length) : article.title
}

export default function SearchHeader({input,search,openSample,onCompare,onSelectInstrument,history,error,storm,home,claim,composing,children,archive,front}:Props) {
  const [draft,setDraft] = useState('')
  const [panel,setPanel] = useState(false)
  const [theme,setTheme] = useState(() => localStorage.getItem('theme')==='dark'?'dark':'light')
  const reduced = useReducedMotion()
  function changeTheme() {
    const toggle = () => setTheme(value=>value==='dark'?'light':'dark')
    if (reduced) toggle()
    else startTransition(toggle)
  }
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme
    for (const name of nightClass.split(' ')) document.documentElement.classList.toggle(name,theme==='dark')
    localStorage.setItem('theme', theme)
  }, [theme])
  useEffect(() => {
    function key(e:KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase()==='k') {
        e.preventDefault()
        setPanel(open => !open)
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])
  function open(text:string,mode:Mode=claim?'claim':'article') {
    setPanel(false)
    setDraft('')
    search(text,mode)
  }
  function readSaved(text:string,mode:Mode='article') {
    setPanel(false)
    setDraft('')
    openSample(text,mode)
  }
  function reopen(item:Recent) {
    if (samples.some(([,url]) => url === item.input)) readSaved(item.input)
    else open(item.input,item.mode ?? 'article')
  }
  const form = <form className="finder" role="search" onSubmit={e => { e.preventDefault(); if (draft.trim()) open(draft.trim()) }}>
    <Search aria-hidden="true"/>
    <textarea rows={1} aria-label={claim?'새 주장 심문':'기사 주소, 본문 또는 주제'} placeholder={claim?'새 주장 심문':input ? '주소, 본문, 주제' : '기사 주소, 본문 또는 주제'} maxLength={30000}
      value={draft} onChange={e => setDraft(e.target.value)} onKeyDown={e => {
        if (e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form?.requestSubmit() }
      }}/>
    <Button size="icon" aria-label="분석하기" disabled={!draft.trim()}><ArrowRight aria-hidden="true"/></Button>
  </form>
  return <>
    <Dialog.Root open={panel} onOpenChange={setPanel}>
    <header className="topbar compact reader-bar" data-topbar>
      <ScrollProgress/>
      <nav aria-label="망루 메뉴">
        <button className="brand" onClick={() => open('')} aria-label="망루 홈">
          <svg viewBox="0 0 36 32" aria-hidden="true" fill="currentColor"><path d="M16 0h4v3l13 6H3l13-6zm-8 11h4v5h4v-5h4v5h4v-5h4v5l8 4H0l8-4zM6 22h24v10h-8v-3a4 4 0 0 0-8 0v3H6Z"/></svg>
          <span>망루</span>
        </button>
        {children}
        {!home && !composing && form}
        <div className="tools">
          <Dialog.Trigger aria-label="최근 기록" title="최근 기록" aria-keyshortcuts="Control+k Meta+k"><Clock3/></Dialog.Trigger>
          {storm}
          <button className="tone-switch" aria-label={theme==='dark' ? '밝은 화면으로 전환' : '어두운 화면으로 전환'} onClick={changeTheme}>
            <ViewTransition update="tone-icon"><i>{theme==='dark' ? <Sun/> : <Moon/>}</i></ViewTransition>
            <span>{theme==='dark'?'라이트':'다크'}</span>
          </button>
        </div>
      </nav>
    </header>
    {composing && <main className="home-page"><Entry claim search={open} openSample={readSaved}/></main>}
    {!home && error && <p className="reader-error" role="alert">{error}</p>}
    {home && <main className="home-page mist-arrive">
      <Entry claim={false} search={open} openSample={readSaved}/>
      {error && <p className="reader-error" role="alert">{error}</p>}
      <SelectedEditionDesk openSample={readSaved} onCompare={onCompare}/>
      {front}
      {onSelectInstrument && <SketchShowcase onSelect={onSelectInstrument}/>}
      <IlluminateStatement
        kicker="// reading manifesto"
        phrases={[
          { text: '기사 제목은 늘 결론부터 던집니다. ' },
          { text: '망루는 그 아래 숨은 ', underline: true },
          { text: '원문 문장과 전자공시 숫자', emphasis: true, underline: true },
          { text: '를 같은 도면 위에 나란히 세웁니다. ' },
          { text: '자동화는 대조를 맡고, ' },
          { text: '판단은 독자가 직접 내립니다.', emphasis: true },
        ]}
        footer={<>
          <span>{'// 원문 스팬 검증'}</span>
          <span>{'// 3개년 공시 대조'}</span>
          <span>{'// 독립 확인 전 구분 표기'}</span>
        </>}
      />
      {archive}
      {history.length > 0 && <section className="home-shelf" aria-labelledby="recent-title">
        <div className="home-heading">
          <h2 id="recent-title">최근 기록</h2>
          <button onClick={() => setPanel(true)}>전체 보기 <ArrowRight aria-hidden="true"/></button>
        </div>
        <ul>{history.slice(0,3).map(item => <li key={item.id}>
          <button className="home-recent" onClick={() => reopen(item)}>{item.title}<ArrowRight aria-hidden="true"/></button>
        </li>)}</ul>
      </section>}
    </main>}
      <Dialog.Portal>
        <Dialog.Overlay className="shade"/>
        <Dialog.Content className="drawer" aria-describedby={undefined}>
          <Dialog.Close className="close" aria-label="닫기"><X/></Dialog.Close>
          <Dialog.Title>최근 기록</Dialog.Title>
          <Command label="최근 읽은 기사">
            <Command.Input placeholder="기록에서 찾기"/>
            <Command.List>
              <Command.Empty>{history.length ? '일치하는 기록이 없습니다.' : '아직 읽은 기사가 없습니다.'}</Command.Empty>
              {history.map(item => <Command.Item key={item.id} value={item.title+' '+item.id} onSelect={() => reopen(item)}>{item.title}</Command.Item>)}
            </Command.List>
          </Command>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  </>
}
