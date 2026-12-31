import { useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { Command } from 'cmdk'
import { ArrowRight, Clock3, Focus, Search, X, ArrowUpRight } from 'lucide-react'
import { Button } from './ui/button'
import { samples, snapshot, type Recent } from '../api'

const moods = {paper:'한지', ink:'먹빛', pine:'솔잎', sky:'새벽'}
type Props = { input?:string; search:(input:string)=>void; history:Recent[]; error:string }

function Landscape() {
  return <svg className="landscape" viewBox="0 0 376 104" fill="none" aria-hidden="true">
    <circle cx="226" cy="34" r="23" fill="var(--rust)"/>
    <g stroke="currentColor" strokeLinecap="round" strokeLinejoin="round">
      <path d="M9 87q31-3 58-22l20 4 26-12 30 14m76-4 25-11 18 4 20-10 19 11 11 1 41 18M42 87l52-13 18-10 16 4m108 0 19-5 15 5 14-12 24 13 25 6m-47-14 11 7 20 4" opacity=".5"/>
      <path d="M32 94l43-7 14 2 34-14 19 1 28-10h35l16 5 28 3 19 9 20-2 35 12 31 1M60 95l33-2 32-14h20l28-9 34 1 48 11 14 6 16-2 25 8M107 94l24-10 21-2 29-9 24 2 39 11 23 9M132 94l20-7 32-10 28 4 29 13m-88 0 32-13 18 3 20 10m-50 0 15-7 16 7"/>
      <path d="M51 99h271M106 103h162M94 39h39m-26-4h36m128-3h35m-27-4h15M76 54h18m145-11h34" opacity=".6"/>
      <path fill="currentColor" d="M166 65l4-14h32l5 15-16-1q-5-16-10 0zm-3-17h46l-4 3h-38zm2-12q13-2 21-11 7 9 22 11l4-2-6 5h-40l-5-5z"/>
      <path strokeWidth="2" d="M171 38v10m10-10v10m10-10v10m10-10v10m-15-24v-8M170 44h32M114 78v-8m6 6V64m9 11v-9m140 15V69m7 11v-9"/>
      <path d="M186 16l14-2-4 4 3 2-13 1m-74 53 2-5 2 5m1-4 3-8 3 8m4 0 2-5 2 5m135 4 3-7 3 7m2 1 2-6 2 6M137 20l4 2 3-3m6 7 3 1 2-2"/>
    </g>
  </svg>
}

export default function SearchHeader({input,search,history,error}:Props) {
  const [draft,setDraft] = useState('')
  const [panel,setPanel] = useState<'history'|'lens'|null>(null)
  const [mood,setMood] = useState(localStorage.getItem('mood') || 'paper')
  const [counts,setCounts] = useState<number[]>([])
  useEffect(()=>{
    let current=true
    snapshot().then(({analyses})=>{
      if(current) setCounts(samples.map(([,url])=>analyses.find(a=>a.input===url || a.article.url===url)?.sources.length??0))
    }).catch(()=>{})
    return ()=>{current=false}
  },[])
  useEffect(() => {
    document.documentElement.dataset.mood = mood
    localStorage.setItem('mood',mood)
  },[mood])
  useEffect(() => {
    function key(e:KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase()==='k') {
        e.preventDefault()
        setPanel(p=>p==='history'?null:'history')
      }
    }
    window.addEventListener('keydown',key)
    return ()=>window.removeEventListener('keydown',key)
  },[])
  function open(text:string) {
    setPanel(null)
    setDraft(text)
    search(text)
  }
  const form = <form className="finder" onSubmit={e=>{e.preventDefault(); if(draft.trim()) open(draft.trim())}}>
    <Search aria-hidden="true"/>
    <textarea rows={1} aria-label="기사 주소나 본문" placeholder={input?'다른 기사 읽기':'기사 주소나 본문을 붙여 넣으세요'} maxLength={30000}
      value={draft} onChange={e=>setDraft(e.target.value)} onKeyDown={e=>{
        if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing){e.preventDefault();e.currentTarget.form?.requestSubmit()}
      }}/>
    <Button size="icon" aria-label="분석하기" disabled={!draft.trim()}><ArrowRight/></Button>
  </form>
  return <>
    <header className={input?'topbar compact':'topbar'}>
      <nav>
        <button className="brand" onClick={()=>open('')} aria-label="망루 홈"><img src="/tower.svg" alt=""/><span>망루</span></button>
        {input && form}
        <div className="tools">
          <button onClick={()=>setPanel('history')} aria-label="최근 기록"><Clock3/><span>최근 기록</span><kbd>⌘ K</kbd></button>
          <button onClick={()=>setPanel('lens')} aria-label="내 렌즈"><Focus/><span>내 렌즈</span></button>
        </div>
      </nav>
    </header>
    {!input && <main className="landing">
      <Landscape/>
      <h1>한 기사, 여러 시선<span>.</span></h1>
      <p>뉴스 속 숫자와 주장을 다른 출처와 대조해 읽습니다.</p>
      {form}
      {error && <p className="error" role="alert">{error}</p>}
      <section className="issue-map" aria-label="저장한 이슈별 출처 수">
        <div><b>이슈 지도</b><small>저장본의 출처 수에 비례한 면적</small></div>
        <div className="samples">{samples.map(([label,url],i)=>
          <button key={url} onClick={()=>open(url)} style={{flex:counts.every(Boolean)&&counts.length?counts[i]:1}}>
            <span>{label}<ArrowUpRight/></span>
            {counts[i]?<strong>{counts[i]}<small>출처</small></strong>:<small>기사 열기</small>}
          </button>)}</div>
      </section>
    </main>}
    <Dialog.Root open={!!panel} onOpenChange={v=>{if(!v)setPanel(null)}}>
      <Dialog.Portal>
        <Dialog.Overlay className="shade"/>
        <Dialog.Content className="drawer" aria-describedby={undefined}>
          <Dialog.Close className="close" aria-label="닫기"><X/></Dialog.Close>
          <Dialog.Title>{panel==='history'?'최근 기록':'내 렌즈'}</Dialog.Title>
          {panel==='history'? <Command label="최근 읽은 기사">
            <Command.Input placeholder="기록에서 찾기"/>
            <Command.List>
              <Command.Empty>일치하는 기록이 없습니다.</Command.Empty>
              {history.map(h=><Command.Item key={h.id} value={h.title+' '+h.id} onSelect={()=>open(h.input)}>{h.title}</Command.Item>)}
            </Command.List>
          </Command> : <>
            <p>읽기 화면의 종이와 잉크를 고르세요.</p>
            {Object.entries(moods).map(([key,name])=><button key={key} data-mood={key} className="swatch" aria-pressed={mood===key} onClick={()=>setMood(key)}>{name}<span>{mood===key?'선택됨':'가 Aa'}</span></button>)}
          </>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  </>
}
