import { useRef, useState } from 'react'
import { ArrowUpRight, Check, Download, PencilLine, Plus, Search, Trash2 } from 'lucide-react'
import { AstrolabePlate } from './SketchPlates'
import './PressJournal.css'

type Source = { title:string; url:string; quote:string; publisher:string; date:string; analysis?:{id:string;sample:boolean} }
export type JournalSeed = Source & { related?:Source }
type Props = { seed?:JournalSeed; onRead:(source:JournalSeed)=>void; onCompare:(seed:JournalSeed)=>void }
type Entry = {
  id:string; day:string; source?:JournalSeed; title:string; prompt:string; note:string
  revisit:string; reflection:string; changes:{day:string; text:string}[]
}
type Book = { entries:Entry[]; drafts:Entry[]; prompt:string }
const storageKey = 'mangroo.press-journal.v1'
const questions = ['어떤 문장이 오래 남았나요?', '두 기사는 무엇을 다르게 봤나요?', '다음 보도에서 무엇을 확인하고 싶나요?']

function today() {
  const date = new Date()
  return [date.getFullYear(),String(date.getMonth()+1).padStart(2,'0'),String(date.getDate()).padStart(2,'0')].join('-')
}

function fresh(prompt:string, source?:JournalSeed):Entry {
  return {
    id:crypto.randomUUID(), day:today(), source, title:source?.title ?? '',
    prompt:source?.related ? questions[1] : prompt, note:'', revisit:'', reflection:'', changes:[]
  }
}

function loadBook() {
  const empty:Book = {entries:[], drafts:[], prompt:questions[0]}
  try {
    const raw = localStorage.getItem(storageKey)
    const book:Book = raw === null ? empty : JSON.parse(raw)
    if (!Array.isArray(book.entries) || !Array.isArray(book.drafts) || typeof book.prompt !== 'string') throw Error()
    return {book, raw}
  } catch {
    return {book:empty, raw:undefined}
  }
}

function Clipping({source}:{source:Source}) {
  return <div className="pj-clip">
    <small>{[source.publisher,source.date].filter(Boolean).join(' / ')}</small>
    <h3>{/^https?:\/\//i.test(source.url)
      ? <a href={source.url} target="_blank" rel="noreferrer">{source.title || '원문'} <ArrowUpRight/></a>
      : source.title}</h3>
    {source.quote && <blockquote>{source.quote}</blockquote>}
  </div>
}

function exportBook(book:Book) {
  const link = document.createElement('a')
  link.download = `망루-읽기일지-${today()}.json`
  link.href = URL.createObjectURL(new Blob([JSON.stringify(book,null,2)], {type:'application/json'}))
  link.click()
  URL.revokeObjectURL(link.href)
}

export default function PressJournal({seed,onRead,onCompare}:Props) {
  const [initial] = useState(loadBook)
  const snapshot = useRef(initial.raw)
  const [book,setBook] = useState(initial.book)
  const [entry,setEntry] = useState(() => {
    const draft = seed ? book.drafts.find(d => d.source && d.source.url === seed.url &&
      d.source.title === seed.title && d.source.related?.url === seed.related?.url && d.source.quote === seed.quote) : book.drafts[0]
    return draft ?? fresh(book.prompt,seed)
  })
  const [error,setError] = useState(initial.raw === undefined ? '기존 일지를 열 수 없습니다. 브라우저 저장 설정을 확인하세요.' : '')
  const [search,setSearch] = useState('')
  const [confirm,setConfirm] = useState(false)
  const heading = useRef<HTMLInputElement>(null)
  const note = useRef<HTMLTextAreaElement>(null)
  const saved = book.entries.find(item => item.id === entry.id)
  const draft = book.drafts.some(item => item.id === entry.id)
  const due = (item:Entry) => item.revisit && item.revisit <= today()
  const archive = [...book.drafts,...book.entries.filter(item => !book.drafts.some(d => d.id === item.id))]
  const term = search.trim().toLowerCase()
  const matches = archive.filter(item => [
    item.title,item.day,item.prompt,item.note,item.reflection,...item.changes.map(change => change.text),
    ...[item.source,item.source?.related].flatMap(source => [source?.publisher,source?.title,source?.quote])
  ].join(' ').toLowerCase().includes(term))
  const revisit = book.entries.filter(due).sort((a,b) => a.revisit.localeCompare(b.revisit))[0]

  function persist(next:Book) {
    try {
      if (snapshot.current === undefined || localStorage.getItem(storageKey) !== snapshot.current) {
        setError('일지를 덮어쓰지 않았습니다. 현재 내용을 내려받은 뒤 새로고침하세요.')
        return false
      }
      const raw = JSON.stringify(next)
      localStorage.setItem(storageKey,raw)
      snapshot.current = raw
      setBook(next)
      setError('')
      return true
    } catch {
      setError('이 브라우저에 저장하지 못했습니다. 나가기 전에 현재 내용을 내려받으세요.')
      return false
    }
  }

  function open(item:Entry) {
    setEntry(item)
    setConfirm(false)
    const field = item.title ? note.current : heading.current
    field?.focus({preventScroll:true})
    field?.scrollIntoView({block:'center'})
  }

  function withoutDraft() {
    return book.drafts.filter(item => item.id !== entry.id)
  }

  function edit(fields:Partial<Entry>) {
    const next = {...entry,...fields}
    setConfirm(false)
    setEntry(next)
    const updated = {...book,drafts:[next,...withoutDraft()]}
    if (!persist(updated)) setBook(updated)
  }

  function save() {
    const changes = entry.reflection.trim()
      ? [...entry.changes,{day:today(),text:entry.reflection.trim()}] : entry.changes
    const next = {...entry,title:entry.title.trim() || entry.source?.title || '제목 없는 기록',changes,reflection:'',
      revisit:entry.reflection.trim() && due(entry) ? '' : entry.revisit}
    if (persist({...book,prompt:entry.prompt.trim() || book.prompt,drafts:withoutDraft(),
      entries:[next,...book.entries.filter(item => item.id !== entry.id)]})) {
      setEntry(next)
      setSearch('')
      setConfirm(false)
    }
  }

  function remove() {
    const next = {...book,drafts:withoutDraft(),entries:draft ? book.entries : book.entries.filter(item => item.id !== entry.id)}
    if (persist(next)) open((draft && saved) || fresh(book.prompt))
  }

  return <section className="pj" aria-label="나의 읽기 일지">
    <header className="pj-head">
      <h1>읽기 일지</h1>
      <button onClick={() => exportBook(book)} disabled={!archive.length}><Download/> 내려받기</button>
      <button className="pj-primary" onClick={() => open(fresh(book.prompt))}><Plus/> 새 기록</button>
    </header>
    {error && <p role="alert">{error}</p>}
    <div className="pj-spread">
      <section className="pj-page mist-arrive" aria-label="기록 쓰기">
        <div className="pj-line">
          <time dateTime={entry.day}>{entry.day.replaceAll('-','. ')}</time>
          <span role="status">{!error && (draft ? '임시 저장됨' : saved ? '저장됨' : '새 기록')}</span>
        </div>
        <input ref={heading} className="pj-title" aria-label="기록 제목" placeholder="오늘 읽은 뉴스의 제목" value={entry.title}
          onChange={e => edit({title:e.target.value})}/>
        {entry.source && <>
          <div className="pj-clips">
            <Clipping source={entry.source}/>
            {entry.source.related && <Clipping source={entry.source.related}/>}
          </div>
          <div className="pj-links">
            {entry.source.analysis || entry.source.url
              ? <button onClick={() => onRead(entry.source!)}>기사 읽기 <ArrowUpRight/></button>
              : <small>저장본 정보가 없어 기사를 다시 열 수 없습니다.</small>}
            <button onClick={() => onCompare(entry.source!)}>보도 비교 <ArrowUpRight/></button>
          </div>
        </>}
        <div className="pj-question">
          <label htmlFor="pj-note">{entry.prompt || '나의 생각'}</label>
          <details>
            <summary><PencilLine/> 질문 바꾸기</summary>
            {questions.map(q => <button key={q} onClick={e => {
              edit({prompt:q})
              e.currentTarget.closest('details')!.open = false
              note.current?.focus()
            }}>{q}</button>)}
            <input aria-label="나만의 질문" placeholder="나만의 질문" value={entry.prompt} onChange={e => edit({prompt:e.target.value})}/>
            <small>저장하면 다음 기록도 이 질문으로 시작합니다.</small>
          </details>
        </div>
        <textarea id="pj-note" ref={note} rows={5} placeholder="기억할 문장과 그 이유를 적어 보세요." value={entry.note}
          onChange={e => edit({note:e.target.value})}/>
        {entry.changes.map((change,i) => <div className="pj-change" key={i}>
          <time>{change.day}</time><p>{change.text}</p>
        </div>)}
        {saved && <div className="pj-reflect">
          <label htmlFor="pj-reflection">다시 읽으니 어떤 생각이 드나요?</label>
          <textarea id="pj-reflection" rows={2} value={entry.reflection} placeholder="달라진 생각은 날짜와 함께 덧붙입니다."
            onChange={e => edit({reflection:e.target.value})}/>
        </div>}
        <div className="pj-actions">
          <label>다시 읽을 날 <input type="date" value={entry.revisit} onChange={e => edit({revisit:e.target.value})}/></label>
          <button className="pj-primary" disabled={!entry.note.trim() || (!draft && !!saved)} onClick={save}>
            <Check/> {saved ? '수정 저장' : '기록 저장'}
          </button>
        </div>
        {(saved || draft) && <div className="pj-delete">
          {confirm ? <>
            <span>{draft ? '임시 수정을 버릴까요?' : '기록을 영구 삭제할까요?'}</span>
            <button onClick={() => setConfirm(false)}>취소</button>
            <button onClick={remove}>{draft ? '버리기' : '삭제'}</button>
          </> : <button onClick={() => setConfirm(true)}><Trash2/> {draft ? '임시 기록 버리기' : '기록 삭제'}</button>}
        </div>}
      </section>
      <aside>
        <h2>지난 기록 <span>{book.entries.length}</span></h2>
        <p>이 브라우저에만 보관합니다. 임시 기록까지 JSON 파일로 내려받을 수 있습니다.</p>
        {revisit && <button className="pj-due" onClick={() => open(book.drafts.find(d => d.id === revisit.id) ?? revisit)}>
          <strong>다시 읽을 때입니다</strong>{revisit.title}
        </button>}
        {archive.length ? <>
          <label className="pj-search"><Search/><input type="search" aria-label="기록 검색" placeholder="제목, 매체, 메모 검색" value={search} onChange={e => setSearch(e.target.value)}/></label>
          {matches.map(item => <button key={item.id} className="pj-item" aria-current={entry.id === item.id} onClick={() => open(item)}>
            <time>{item.day}</time> {book.drafts.includes(item) && <small>임시 기록</small>}
            <strong>{item.title || item.note || '제목 없는 기록'}</strong>
            {item.source?.publisher && <small>{item.source.publisher}</small>}
          </button>)}
          {!matches.length && <p>일치하는 기록이 없습니다.</p>}
        </> : <div className="pj-empty">
          <figure className="plate-frame pj-plate"><AstrolabePlate/><figcaption>Fig. 05 — 읽기 일지 도판</figcaption></figure>
          <h3>첫 장을 펼치세요.</h3>
          <p>기사나 보도 비교에서 기록을 시작하면 출처와 인용문이 함께 남습니다. 지금 바로 한 줄을 적어도 좋습니다.</p>
          <button onClick={() => note.current?.focus()}>첫 문장 쓰기 <PencilLine/></button>
        </div>}
      </aside>
    </div>
  </section>
}
