import { useState } from 'react'
import { ArrowUpRight, ChevronDown, CornerDownRight } from 'lucide-react'
import { wikiCards, type Analysis, type Recent } from '../api'

type Props = {data:Analysis;trail:Recent[];search:(input:string,trail:Recent[])=>void}

export default function WikiRabbitHole({data:d,trail,search}: Props) {
  const [open,setOpen] = useState(0)
  const cards = wikiCards(d)
  if (!cards.length) return null
  return <section className="wiki">
    <h2>위키로 더 읽기</h2>
    <nav aria-label="탐색 경로">{trail.map((step,i)=>
      <button key={i} onClick={()=>search(step.input,trail.slice(0,i))}>{step.title.slice(0,18)} ›</button>)}
      <span>{d.article.title.slice(0,22)} › {cards[open]?.term || '관련 개념'}</span>
    </nav>
    {cards.map((w,i)=><div key={w.url} className="wiki-item">
      <button aria-expanded={open===i} onClick={()=>setOpen(open===i?-1:i)}>{w.term}<ChevronDown/></button>
      {open===i && <div>
        {w.thumbnail && <img className="wiki-thumb" src={w.thumbnail} alt="" referrerPolicy="no-referrer" loading="lazy" decoding="async" onError={event => { event.currentTarget.hidden = true }}/>}
        <p>{w.summary} <a href={w.url} target="_blank" rel="noreferrer">위키백과 <ArrowUpRight/></a></p>
        {w.for_me_one_liner && <p className="note"><b>AI 해설</b> {w.for_me_one_liner}</p>}
        {w.questions.map((q,j)=><button key={q} className="question" onClick={()=>search(q,[...trail,{input:d.input,id:d.id,title:d.article.title}])}>
          <span>{['회의','산업','소비'][j]}</span>{q}<CornerDownRight/></button>)}
      </div>}
    </div>)}
  </section>
}
