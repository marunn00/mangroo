import { useEffect, useState } from 'react'
import { animate, useReducedMotion } from 'motion/react'
import { compactWon, matchesSource, type Analysis, type Article, type Citation, type Photo } from '../api'
import { SummaryTabs } from './CitationReader'
import { ObservatoryLayersPlate } from './SketchPlates'

const tiers:Record<string,string> = { T1:'공식', T2:'기관', T3:'보도', T4:'참고' }
const moods:Record<string,string> = { growth:'성장', alert:'경고', tech:'기술', policy:'정책' }
const tickerMotion = { duration:0.65, ease:'easeOut' } as const

function tickAmount(value:string, progress:number) {
  if (progress===1) return value
  const compound = /^(\d+)천(\d{1,3})(억.*)$/.exec(value)
  if (compound) {
    const amount = Math.floor((Number(compound[1])*1000 + Number(compound[2])) * progress)
    const thousands = Math.floor(amount/1000)
    return `${thousands ? `${thousands}천` : ''}${amount%1000 || (thousands ? '' : '0')}${compound[3]}`
  }
  return value.replace(/^([+-]?\d+(?:,\d{3})*(?:\.\d+)?)(?=\D*$)/, token => {
    const decimals = token.split('.')[1]?.length || 0
    return (Number(token.replaceAll(',','')) * progress).toLocaleString('ko-KR', {
      useGrouping:token.includes(','), minimumFractionDigits:decimals, maximumFractionDigits:decimals,
    })
  })
}

function NumberTicker({value}:{value:string}) {
  const reduce = useReducedMotion()
  const [progress,setProgress] = useState(1)
  useEffect(() => {
    if (reduce) return
    const animation = animate(0, 1, {...tickerMotion, onUpdate:setProgress})
    return () => animation.stop()
  }, [reduce,value])
  const display = tickAmount(value,reduce ? 1 : progress)
  const unit = display.match(/(?:달러|원|엔|유로|%|위|점|개|년)$/)?.[0] || ''
  return <dd aria-label={value}><span aria-hidden="true">{display.slice(0,display.length-unit.length)}</span>{unit && <em aria-hidden="true">{unit}</em>}</dd>
}

function numberSource(data:Analysis, value:string) {
  const {article,sources} = data
  if (!value || !article.url || sources[0]?.url!==article.url) return
  const exact = new RegExp(`(?<!\\d)(?<!\\d[.,])${value.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')}(?!\\d|[.,]\\d)`)
  for (const field of ['text','title'] as const) {
    const text = article[field]
    if (!text || sources[0][field]!==text) continue
    const match = exact.exec(text)
    if (!match) continue
    const start = Array.from(text.slice(0,match.index)).length
    const ref:Citation = {source_index:1,role:'original',url:article.url,field,start,end:start+Array.from(value).length,quote:value}
    if (matchesSource(ref,sources)) return ref
  }
}

function plainThumbnail(image:HTMLImageElement) {
  if (image.naturalWidth<2 || image.naturalHeight<2) return true
  const canvas = document.createElement('canvas')
  canvas.width = 16
  canvas.height = 10
  const context = canvas.getContext('2d')
  if (!context) return false
  context.drawImage(image,0,0,canvas.width,canvas.height)
  let pixels
  try {
    pixels = context.getImageData(0,0,canvas.width,canvas.height).data
  } catch (error) {
    if (error instanceof DOMException && error.name==='SecurityError') return false
    throw error
  }
  let grayscale = true
  for (let i=0; i<pixels.length; i+=4) {
    if (pixels[i]!==pixels[i+1] || pixels[i]!==pixels[i+2]) grayscale = false
    if (!grayscale && (pixels[i]!==pixels[0] || pixels[i+1]!==pixels[1] || pixels[i+2]!==pixels[2])) return false
  }
  return true
}

export function OutletThumb({name,src,className}:{name:string;src:string;className?:string}) {
  const [failed,setFailed] = useState(false)
  const url = src && URL.canParse(src,location.origin) ? new URL(src,location.origin) : null
  const blocked = /(^|\.)kpmg\.com\.?$/i
  const show = !failed && url && /^https?:$/.test(url.protocol) && !blocked.test(url.hostname) && !blocked.test(name)
  return show
    ? <img className={className} src={src} alt="" referrerPolicy="no-referrer" loading="lazy" decoding="async"
        onError={() => setFailed(true)} onLoad={event => setFailed(plainThumbnail(event.currentTarget))}/>
    : <strong className={`outlet-monogram ${className || ''}`} aria-hidden="true">{name.replace(/^www\./,'').slice(0,2).toUpperCase()}</strong>
}

function articlePhotos(article:Article) {
  return article.photos?.length ? article.photos : article.image ? [{url:article.image, credit:article.credit || '', kind:'photo'}] : []
}

export function ArticlePhotos({article}:{article:Article}) {
  const photos = articlePhotos(article)
  return photos.map(photo => <Frame key={photo.url} photo={photo} href={article.url}/>)
}

function Frame({photo, href}:{photo?:Photo; href?:string}) {
  const [failed,setFailed] = useState(false)
  if (!photo?.url || failed) return null
  return <figure className="photo" data-photo>
    <div className="frame">
      <img src={photo.url} alt={photo.credit || '기사 사진'} referrerPolicy="no-referrer" loading="lazy" decoding="async" onError={() => setFailed(true)}/>
    </div>
    <figcaption>{photo.credit || '사진 출처 미표기'} {href && <a href={href} target="_blank" rel="noreferrer">기사 원문 ↗</a>}</figcaption>
  </figure>
}

export default function VisualHero({data}:{data:Analysis}) {
  const article = data.article
  const story = data.story
  const photos = articlePhotos(article)
  const heroUrl = photos[0]?.url || ''
  const candidates = data.sources.filter(row => {
    const src = row.image || row.thumbnail || row.favicon
    return row.url && row.url!==article.url && (!heroUrl || (src!==heroUrl && row.image!==heroUrl && row.thumbnail!==heroUrl))
  })
  const thumbs = [...candidates.filter(row=>row.image || row.thumbnail || row.favicon),
    ...candidates.filter(row=>!row.image && !row.thumbnail && !row.favicon && row.kind==='cross')].slice(0,8)
  const kind = data.claims.some(claim => claim.category==='forecast') ? '전망' : data.claims.some(claim => claim.category==='benchmark') ? '성능' : '수치'
  const heroes = (story?.hero_numbers || []).slice(0,3)
  return <header id="article" className="hero mist-arrive" data-hero data-mood={story?.accent_mood || 'growth'}>
    <div>
      <div className="badges">
        <span>{article.tier} {tiers[article.tier] || ''}</span>
        <span>{moods[story?.accent_mood || ''] || story?.accent_mood || kind}</span>
      </div>
      <small>{article.sitename || article.domain} {article.published_at?.slice(0,10)} {article.url && <a href={article.url} target="_blank" rel="noreferrer">원문 ↗</a>}</small>
      <h1>{compactWon(story?.one_line_meaning || article.title)}</h1>
      {story?.one_line_meaning && story.one_line_meaning!==article.title && <p className="deck">{article.title}</p>}
      {!!heroes.length && <dl className="numbers">
        {heroes.map(item => {
          const ref = numberSource(data,item.value)
          return <div key={item.value+item.label}>
            <dt>{item.label}{ref && <sup> <a href={ref.url} target="_blank" rel="noreferrer" title={ref.quote} aria-label={`기사 원문: ${ref.quote}`}>[{ref.source_index}]</a></sup>}</dt>
            <NumberTicker value={compactWon(item.value)}/>
          </div>
        })}
      </dl>}
      <SummaryTabs data={data}/>
    </div>
    <div>
      {photos.length > 0 ? <Frame key={heroUrl} photo={photos[0]} href={article.url}/> : (
        <figure className="plate-frame mist-arrive">
          <ObservatoryLayersPlate/>
          <figcaption>Fig. 04 — 원문·공시 해부 도면</figcaption>
        </figure>
      )}
      {!!thumbs.length && <div className="thumbs" aria-label="출처 썸네일">{thumbs.map(row => {
        const src = row.image || row.thumbnail || ''
        const name = row.sitename || row.domain
        return <a key={row.url+src} href={row.url} target="_blank" rel="noreferrer" title={row.title}>
          <OutletThumb name={name} src={src}/><span>{name}</span>
        </a>
      })}</div>}
    </div>
  </header>
}
