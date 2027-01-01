import { useEffect, useRef, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import * as Tabs from '@radix-ui/react-tabs'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { findAndReplace } from 'mdast-util-find-and-replace'
import type { Root, Link } from 'mdast'
import { BookOpen, Download, X } from 'lucide-react'
import { compactWon, post, snapshot, TIMEOUT, type Analysis, type Dossier } from '../api'
import { download } from './CitationReader'

function citationLinks(count:number) {
  return (tree:Root)=>{
    findAndReplace(tree,[/\[\s*(\d+(?:\s*,\s*\d+)*)\s*\]/g,(_,group:string)=>
      group.split(',').map(Number).filter(i=>i>=1 && i<=count).map((i):Link=>({
        type:'link',url:`#ref-${i}`,children:[{type:'text',value:`⁽${i}⁾`}]
      }))],{ignore:['link','linkReference']})
  }
}

export default function StormDialog({data,offline,debate=false}:{data?:Analysis;offline:boolean;debate?:boolean}) {
  const [report,setReport] = useState<Dossier>()
  const active = useRef<AbortController|null>(null)
  useEffect(()=>()=>active.current?.abort(),[])
  const [busy,setBusy] = useState(false)
  const [saved,setSaved] = useState(false)
  async function load() {
    if (report || busy) return
    setBusy(true)
    const request = new AbortController()
    active.current=request
    try {
      if (offline || !data) throw Error()
      const book=await post<Dossier>('storm',{topic:data.article.title.slice(0,180),id:data.id,sources:data.sources},TIMEOUT.report,request.signal)
      if(!request.signal.aborted) setReport(book)
    } catch {
      if(request.signal.aborted) return
      try {
        const {storm,analyses} = await snapshot(request.signal)
        if(request.signal.aborted) return
        const issue = data ?? analyses[0]
        const book = typeof storm.markdown==='string' ? storm as Dossier :
          (storm as Record<string,Dossier>)[issue.id] || (storm as Record<string,Dossier>)[issue.input]
        if (!book || !(book.topic===issue.article.title || book.sources.some(r=>r.url && issue.sources.some(s=>s.url===r.url)))) throw Error()
        setReport(book)
        setSaved(true)
      } catch {
        if(request.signal.aborted || !data) return
        const sources=data.sources.filter(s=>s.url&&!s.rss_only)
        const markdown=sources.map((s,i)=>`## ${s.title} [${i+1}]`).join('\n\n')
        setReport({topic:data.article.title,markdown,sources,personas:[],mode:'extractive'})
        setSaved(true)
      }
    } finally {if(!request.signal.aborted)setBusy(false)}
  }
  const label=report?.mode==='extractive'?'출처별 원문 발췌':report?.mode==='multi_perspective_gemini'?'Gemini 세 관점 분석':report?.mode==='storm'?'STORM 심층 보고서':'심층 보고서'
  return <Dialog.Root onOpenChange={v=>{if(v)void load();else {active.current?.abort();setBusy(false)}}}>
    <Dialog.Trigger className={debate?'debate-open':'storm'} aria-label={debate?'STORM 3인 전문가 토론 열기':'STORM 심층 보고서'}><BookOpen aria-hidden="true"/><span>{debate?'STORM 3인 전문가 토론 열기':'STORM'}</span></Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="shade"/>
      <Dialog.Content className="publication" aria-describedby={undefined}>
        <Dialog.Close className="close" aria-label="보고서 닫기"><X/></Dialog.Close>
        <small>{label} {saved || report?.cached?' / 저장 자료':''}</small>
        <Dialog.Title>{report?.topic || data?.article.title || '첫 면 심층 보고서'}</Dialog.Title>
        {!busy && !report && <p role="alert">저장된 보고서를 열지 못했습니다. 다시 시도해 주세요.</p>}
        {busy && <div role="status"><progress aria-label="보고서 준비 중"/><p>출처 대조와 인터뷰 기록을 준비합니다. 최대 3분이 걸릴 수 있습니다.</p></div>}
        {report?.mode==='extractive' && <p>수집한 자료로 구성한 문답입니다. 실시간 STORM 실행이나 실제 인터뷰 결과가 아닙니다.</p>}
        {report && <>
          <Tabs.Root defaultValue={debate && report.conversation_log?.length?'log':'report'}>
            <Tabs.List aria-label="심층 조사 보기">
              <Tabs.Trigger value="report">보고서</Tabs.Trigger>
              <Tabs.Trigger value="log" disabled={!report.conversation_log?.length}>전문가 Q&A 토론록</Tabs.Trigger>
            </Tabs.List>
            <Tabs.Content value="report">
              <div className="personas">{report.personas.map(p=><p key={p}>{p}</p>)}</div>
              {report.outline && <details><summary>목차</summary><pre>{report.outline}</pre></details>}
              <Markdown remarkPlugins={[remarkGfm,[citationLinks,report.sources.length]]} components={{img:()=>null}}>
                {compactWon(report.markdown)}
              </Markdown>
            </Tabs.Content>
            <Tabs.Content value="log">
              {report.mode!=='extractive' && <small>세 관점으로 구성한 모의 문답이며 실제 인물의 발언이 아닙니다.</small>}
              {report.conversation_log?.map(log=><section key={log.perspective}>
                <h3>{log.perspective}</h3>
                {log.dlg_turns.map((turn,i)=><div key={i}>
                  <b>{turn.user_utterance}</b>
                  <Markdown remarkPlugins={[remarkGfm,[citationLinks,report.sources.length]]} components={{img:()=>null}}>
                    {compactWon(turn.answer)}
                  </Markdown>
                </div>)}
              </section>)}
            </Tabs.Content>
          </Tabs.Root>
          <h3>각주</h3>
          {report.sources.map((s,i)=><p key={i} id={`ref-${i+1}`}>{s.url?<a href={s.url} target="_blank" rel="noreferrer">[{i+1}] {s.title} ↗</a>:`[${i+1}] ${s.title}`}</p>)}
          <button onClick={()=>download(report.topic,report.markdown,report.sources)}><Download/> .md 저장</button>
        </>}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
