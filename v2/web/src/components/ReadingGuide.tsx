import { useEffect, useLayoutEffect, useState, type ReactNode } from 'react'
import { ArrowRight } from 'lucide-react'
import { counterEvidence, samples, type Analysis } from '../api'
import { Cite } from './CitationReader'
import { AnnualResults, chartViews } from './AdaptiveArtifactCanvas'
import { financialCompanies } from './FocusEdition'
import type { Saved } from './Library'
import EvidenceDesk from './EvidenceDesk'
import FollowupThread from './FollowupThread'

const lenses = ['근거', '숫자', '반론', '도표', '함께 읽기'] as const
type Lens = typeof lenses[number]
const anchors:Record<string,Lens> = {
  '#compare':'근거','#story':'도표','#questions':'함께 읽기','#audit':'함께 읽기','#related':'함께 읽기',
}

export function ReadingGuide({data,charts,reading,filter}:{data:Analysis;charts:ReactNode;reading:ReactNode;filter?:number[]}) {
  const [hash,setHash] = useState(()=>location.hash)
  const [preference,setPreference] = useState(()=>lenses.find(l=>l===localStorage.getItem('reading-lens')) || lenses[0])
  const {beats,extra} = chartViews(data)
  const rows = data.story?.adaptive_data.rows.filter(row=>row.before && row.after) || []
  const other = counterEvidence(data,filter)
  const companies = financialCompanies(data)
  const available = {
    근거:data.claims.length>0, 숫자:rows.length>0 || companies.length>0, 반론:other.length>0,
    도표:!!charts && !!(beats.length || extra.length), '함께 읽기':!!reading,
  }
  const visible = lenses.filter(l=>available[l])
  const requested = anchors[hash] || preference
  const lens = available[requested] ? requested : visible[0]
  useEffect(()=>{
    const follow = ()=>setHash(location.hash)
    window.addEventListener('hashchange',follow)
    return ()=>window.removeEventListener('hashchange',follow)
  },[])
  useLayoutEffect(()=>{
    if (!anchors[hash]) return
    const target = document.getElementById(hash.slice(1))
    if (target instanceof HTMLDetailsElement) target.open = true
    target?.scrollIntoView()
  },[hash])
  if (!lens) return null
  return <section className="guide" aria-label="살펴보기">
    <div><h2>살펴보기</h2>
      <div className="folder-filter" aria-label="나의 읽기 관점">{visible.map(l=><button key={l} aria-pressed={l===lens} onClick={()=>{
        if (anchors[hash]) {
          history.replaceState(history.state,'',location.pathname+location.search)
          setHash('')
        }
        setPreference(l)
        localStorage.setItem('reading-lens',l)
      }}>{l}</button>)}</div>
    </div>
    <div>
      {lens==='근거' && <EvidenceDesk data={data}/>}
      {lens==='숫자' && <>
        {!!companies.length && <AnnualResults companies={companies}/>}
        {!!rows.length && <h3>원문에서 달라진 수치</h3>}
        {rows.map(r=><p key={r.label+r.after}>{r.label}　{r.before}에서 {r.after}로 <Cite s={data.article} label="[1]"/></p>)}
      </>}
      {lens==='반론' && <>
        <h3>반대 근거로 검토할 자료</h3>
        {other.map(a=><article key={a.url}><a href={a.url} target="_blank" rel="noreferrer">{a.title} ↗</a>
          {a.lines?.length ? a.lines.map(line=><p key={line}>{line}</p>) : a.why && <p>{a.why}</p>}
        </article>)}
      </>}
      {lens==='도표' && charts}
      {lens==='함께 읽기' && reading}
    </div>
  </section>
}

export function Assistant({result,offline,folders,read,example,home}:{result?:Analysis;offline:boolean;folders:{name:string;articles:Saved[]}[];read:(item:Saved)=>void;example:(url:string)=>void;home:()=>void}) {
  return <main className="home-page helper">
    <h1>AI 도우미</h1>
    <p>저장한 기사에서 질문과 관련된 구절을 찾습니다. Codex에 대조를 요청할 때만 선택한 주장과 발췌를 보냅니다.</p>
    <div className="assistant-sources">
      <button onClick={home}>새 기사 고르기 <ArrowRight/></button>
      <select aria-label="폴더의 기사 선택" value="" onChange={e=>{
        const item = folders.flatMap(f=>f.articles).find(a=>a.id===e.target.value)
        if (item) read(item)
      }}><option value="">폴더에서 고르기</option>
        {folders.map(f=><optgroup key={f.name} label={f.name}>{f.articles.map(a=><option key={a.id} value={a.id}>{a.title}</option>)}</optgroup>)}
      </select>
    </div>
    {result ? <>
      <h2>{result.article.title}</h2>
      <FollowupThread key={result.id} data={result} offline={offline}/>
      <EvidenceDesk data={result}/>
    </> : <section className="home-shelf"><h2>예시로 시작하기</h2>
      {samples.map(([title,url])=><button className="home-recent" key={url} onClick={()=>example(url)}>{title}<ArrowRight/></button>)}
    </section>}
  </main>
}
