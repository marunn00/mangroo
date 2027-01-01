import type { ReactNode } from 'react'
import { ArrowRight } from 'lucide-react'
import './SketchPlates.css'

type PlateProps = { className?: string }

/** Fig. 01 — Dual-profile classical marble bust engraving for headline contrast & comparison. */
export function JanusPlate({ className }: PlateProps) {
  return <svg className={`landscape sketch-plate ${className || ''}`} viewBox="0 0 280 220" aria-hidden="true">
    <g className="sketch-guide">
      <line x1="140" y1="12" x2="140" y2="208" strokeDasharray="3 4"/>
      <line x1="36" y1="108" x2="244" y2="108" strokeDasharray="2 5"/>
      <circle cx="140" cy="108" r="76" strokeDasharray="2 4"/>
      <path d="M134 22h12m-6-6v12M134 198h12m-6-6v12"/>
    </g>
    <g className="sketch-line">
      {/* Plinth pedestal */}
      <path d="M88 196h104M96 186h88l6 10H90zM108 186l6-24h52l6 24"/>
      <path d="M114 176h52M104 191h72" className="sketch-hatch"/>
      {/* Left classical profile */}
      <path d="M140 48c-22 0-40 12-46 30-3 9-1 16-7 23l-9 10c-2 2-1 5 2 6l7 2-3 7c-1 2 1 5 4 5h4l-2 7c0 3 2 5 5 6l4 2c2 9 8 15 17 17l14 1"/>
      {/* Left brow, eye, cheek hatching */}
      <path d="M98 92c7-3 14-2 20 1M101 101c4-2 8-1 12 1M104 103c2 1 5 1 7 0"/>
      <path d="M96 126c7 2 13 1 18-2M100 137c8 1 15-1 21-4"/>
      {/* Left sculpted hair & laurel curls */}
      <path d="M138 52c-16 2-28 10-35 22 9-4 18-5 27-2-11 4-20 10-25 18 10-3 19-2 26 2-7 5-12 12-13 21 5-6 12-10 20-11"/>
      <path d="M114 66c6 4 13 5 21 3M110 78c7 3 15 3 23 1M119 114c4 9 11 16 20 20" className="sketch-hatch"/>
      {/* Left beard carving */}
      <path d="M101 146c5 8 12 12 20 13M108 142c5 9 12 14 21 15M116 138c5 8 11 13 19 15" className="sketch-hatch"/>
      {/* Right classical profile (mirrored counterpart) */}
      <path d="M140 48c22 0 40 12 46 30 3 9 1 16 7 23l9 10c2 2 1 5-2 6l-7 2 3 7c1 2-1 5-4 5h-4l2 7c0 3-2 5-5 6l-4 2c-2 9-8 15-17 17l-14 1"/>
      {/* Right brow, eye, cheek hatching */}
      <path d="M182 92c-7-3-14-2-20 1M179 101c-4-2-8-1-12 1M176 103c-2 1-5 1-7 0"/>
      <path d="M184 126c-7 2-13 1-18-2M180 137c-8 1-15-1-21-4"/>
      {/* Right sculpted hair & laurel curls */}
      <path d="M142 52c16 2 28 10 35 22-9-4-18-5-27-2 11 4 20 10 25 18-10-3-19-2-26 2 7 5 12 12 13 21-5-6-12-10-20-11"/>
      <path d="M166 66c-6 4-13 5-21 3M170 78c-7 3-15 3-23 1M161 114c-4 9-11 16-20 20" className="sketch-hatch"/>
      {/* Right beard carving */}
      <path d="M179 146c-5 8-12 12-20 13M172 142c-5 9-12 14-21 15M164 138c-5 8-11 13-19 15" className="sketch-hatch"/>
      {/* Center chisel seam */}
      <path d="M140 50v114" strokeWidth="1.15"/>
    </g>
    <circle className="sketch-ember" cx="140" cy="40" r="3.4"/>
    <circle className="sketch-ember-ring" cx="140" cy="40" r="8"/>
  </svg>
}

/** Fig. 02 — Classical owl of Minerva perched on archival ledgers for primary-source & filing audit. */
export function OwlLedgerPlate({ className }: PlateProps) {
  return <svg className={`landscape sketch-plate ${className || ''}`} viewBox="0 0 280 220" aria-hidden="true">
    <g className="sketch-guide">
      <line x1="140" y1="14" x2="140" y2="206" strokeDasharray="3 4"/>
      <ellipse cx="140" cy="184" rx="84" ry="14" strokeDasharray="2 4"/>
      <path d="M46 48h14m-7-7v14M220 48h14m-7-7v14"/>
    </g>
    <g className="sketch-line">
      {/* Stacked archival books / filings */}
      <path d="M74 166l66-14 68 15-66 15z"/>
      <path d="M74 166v14l68 16 66-15v-14"/>
      <path d="M142 182v14M82 173l56 13M148 186l54-12" className="sketch-hatch"/>
      <path d="M84 150l58-12 58 13-58 13z"/>
      <path d="M84 150v12l58 13 58-13v-12"/>
      <path d="M142 163v12"/>
      {/* Owl silhouette & posture */}
      <path d="M118 46c8-10 36-10 44 0 8 10 9 23 5 35 9 14 13 33 8 52-4 14-14 22-26 24-13 2-26-4-32-16-8-16-8-38 2-56-6-13-7-28-1-39z"/>
      {/* Facial disc & ear tufts */}
      <path d="M118 46l-7-9 14 4M162 46l7-9-14 4"/>
      <path d="M117 64c4-11 16-14 23-6 7-8 19-5 23 6 2 10-5 19-16 19-3 0-5-1-7-3-2 2-4 3-7 3-11 0-18-9-16-19z"/>
      {/* Beak */}
      <path d="M140 66l-4 8 4 5 4-5z"/>
      {/* Wing fold & feather engraving */}
      <path d="M112 90c10 10 16 26 14 48M168 86c-8 14-14 30-14 52"/>
      <path d="M126 96c8 3 18 3 26 0M124 108c10 3 20 3 28 0M125 120c9 3 18 3 26 0M129 132c7 2 14 2 20 0" className="sketch-hatch"/>
      <path d="M156 98l12 18M154 112l12 18M152 126l10 16" className="sketch-hatch"/>
      {/* Talons gripping ledger */}
      <path d="M124 152l-5 10m7-9l-1 10m5-10l3 9M150 153l-3 9m6-9l2 10m3-10l6 8"/>
    </g>
    <circle className="sketch-ember" cx="129" cy="65" r="2.8"/>
    <circle className="sketch-ember" cx="151" cy="65" r="2.8"/>
  </svg>
}

/** Fig. 03 — Sculpted marble hand holding calipers & ember flame for logical cross-examination. */
export function ScaleHandPlate({ className }: PlateProps) {
  return <svg className={`landscape sketch-plate ${className || ''}`} viewBox="0 0 280 220" aria-hidden="true">
    <g className="sketch-guide">
      <line x1="60" y1="168" x2="216" y2="54" strokeDasharray="3 4"/>
      <circle cx="190" cy="68" r="34" strokeDasharray="2 4"/>
      <line x1="190" y1="24" x2="190" y2="112" strokeDasharray="2 4"/>
    </g>
    <g className="sketch-line">
      {/* Classical sculpted hand open diagonally */}
      <path d="M46 154c18-10 36-18 54-20 12-2 22-8 34-16l18-12c5-3 10 1 7 6l-18 17 28-14c5-2 9 3 5 7l-27 18 25-9c5-2 8 3 4 7l-28 15 17-4c4-1 7 3 3 7l-26 12c-16 7-35 9-54 6-14-2-26 2-38 8"/>
      {/* Anatomical palm & knuckle shading */}
      <path d="M72 146c14 4 28 3 42-3M82 156c16 3 32 1 46-5M104 134l12-8M116 144l14-8" className="sketch-hatch"/>
      {/* Precision drafting torch / plumb staff */}
      <path d="M110 164l68-94 12 8-68 94z"/>
      <path d="M168 62l22 15M163 69l22 15M128 138l12 8" className="sketch-hatch"/>
      {/* Caliper balance arcs */}
      <path d="M174 58c8-16 24-22 36-10 10 10 6 28-10 36"/>
      <path d="M180 62l16-22M186 67l22-14" className="sketch-hatch"/>
    </g>
    {/* Signal ember flame at tip */}
    <path className="sketch-ember-fill" d="M196 34c5 8 7 15 2 22-4 6-12 6-15 0-3-6 2-12 6-16 2-2 5-4 7-6z"/>
    <circle className="sketch-ember-ring" cx="192" cy="48" r="11"/>
  </svg>
}

/** Fig. 04 — Exploded isometric architectural layers (Santal-inspired cutaway) for deep analysis & previews. */
export function ObservatoryLayersPlate({ className }: PlateProps) {
  return <svg className={`landscape sketch-plate ${className || ''}`} viewBox="0 0 280 220" aria-hidden="true">
    <g className="sketch-guide">
      <line x1="28" y1="110" x2="252" y2="110" strokeDasharray="2 5"/>
      <line x1="140" y1="16" x2="140" y2="204" strokeDasharray="2 5"/>
    </g>
    <g className="sketch-line">
      {/* Plane 1: back grid */}
      <polygon points="44,58 96,42 96,178 44,162"/>
      <path d="M56 54v112M70 50v120M84 46v128M44 84l52-10M44 110l52 0M44 136l52 10" className="sketch-hatch"/>
      {/* Plane 2: structural truss */}
      <polygon points="104,48 158,34 158,186 104,172"/>
      <path d="M104 48l54 138M158 34l-54 138M131 41v138M104 110h54" className="sketch-hatch"/>
      {/* Plane 3: dense measurement slats */}
      <polygon points="166,40 214,28 214,192 166,180"/>
      <path d="M166 56l48-10M166 74l48-8M166 92l48-5M166 110l48 0M166 128l48 5M166 146l48 8M166 164l48 10" strokeWidth="1.4"/>
      {/* Plane 4: front datum prism */}
      <polygon points="222,36 250,28 250,192 222,184"/>
      <circle cx="236" cy="110" r="8"/>
    </g>
    <circle className="sketch-ember" cx="236" cy="110" r="3.2"/>
    <line className="sketch-ember-stroke" x1="158" y1="110" x2="228" y2="110"/>
  </svg>
}

/** Fig. 05 — Engraved astrolabe & chronicle folio for timeline, journal, and archive pages. */
export function AstrolabePlate({ className }: PlateProps) {
  return <svg className={`landscape sketch-plate ${className || ''}`} viewBox="0 0 280 220" aria-hidden="true">
    <g className="sketch-guide">
      <circle cx="140" cy="108" r="78" strokeDasharray="2 4"/>
      <line x1="48" y1="108" x2="232" y2="108" strokeDasharray="3 4"/>
      <line x1="140" y1="20" x2="140" y2="196" strokeDasharray="3 4"/>
    </g>
    <g className="sketch-line">
      <circle cx="140" cy="108" r="64"/>
      <circle cx="140" cy="108" r="46" className="sketch-hatch"/>
      <ellipse cx="140" cy="108" rx="64" ry="24" transform="rotate(-24 140 108)"/>
      <ellipse cx="140" cy="108" rx="64" ry="24" transform="rotate(24 140 108)" className="sketch-hatch"/>
      <path d="M140 30v14M140 172v14M62 108h14M204 108h14"/>
      <path d="M98 166c16-8 28-8 42 0 14-8 26-8 42 0v22c-16-8-28-8-42 0-14-8-26-8-42 0z"/>
      <line x1="140" y1="166" x2="140" y2="188"/>
    </g>
    <circle className="sketch-ember" cx="182" cy="84" r="3.4"/>
    <circle className="sketch-ember-ring" cx="182" cy="84" r="8"/>
  </svg>
}

/** Fig. 06 — Copperplate engraved industrial barometer & weather compass for PressDesk clippings. */
export function CompassBarometerPlate({ className }: PlateProps) {
  return <svg className={`landscape sketch-plate weather-print ${className || ''}`} viewBox="0 0 360 156" aria-hidden="true">
    <g className="sketch-guide">
      <line x1="12" y1="84" x2="348" y2="84" strokeDasharray="2 4"/>
      <line x1="180" y1="10" x2="180" y2="146" strokeDasharray="2 4"/>
    </g>
    <g className="sketch-line">
      {/* Left barometer sun / semiconductor sector */}
      <circle cx="72" cy="78" r="38"/>
      <circle cx="72" cy="78" r="18"/>
      <path d="M72 28v10M72 118v10M22 78h10M112 78h10M37 43l7 7M100 106l7 7M107 43l-7 7M44 106l-7 7"/>
      <path d="M60 66l24 24M66 60l24 24" className="sketch-hatch"/>
      {/* Center compass dial */}
      <circle cx="180" cy="78" r="54"/>
      <circle cx="180" cy="78" r="42" strokeDasharray="2 3"/>
      <path d="M180 24v12M180 120v12M126 78h12M222 78h12"/>
      <path d="M180 38l8 40-8 40-8-40z" className="sketch-hatch"/>
      {/* Right overcast & stratified sector */}
      <path d="M248 92h84c10 0 16-6 16-14 0-7-5-13-13-14-3-12-13-20-26-20-12 0-22 7-26 17-3-1-6-2-9-2-12 0-22 9-22 20 0 7 4 13 10 13z"/>
      <path d="M256 106h68M264 116h52M274 126h32" className="sketch-hatch"/>
      {/* Connecting baseline ticks */}
      <path d="M110 78h16M234 78h14"/>
    </g>
    {/* Signal needle pointing toward clear sector */}
    <line className="sketch-ember-stroke" x1="180" y1="78" x2="146" y2="54" strokeWidth="1.6"/>
    <circle className="sketch-ember" cx="180" cy="78" r="3.2"/>
    <circle className="sketch-ember" cx="72" cy="78" r="3.2"/>
  </svg>
}

export type SketchCardAction = 'press' | 'analysis' | 'claim'

/** Aonnoy-inspired 3-column architectural engraving showcase for MANGROO's core instruments. */
export function SketchShowcase({ onSelect }: { onSelect: (target: SketchCardAction) => void }) {
  const items: {
    no: string
    tag: string
    title: string
    desc: string
    fig: string
    action: SketchCardAction
    plate: ReactNode
  }[] = [
    {
      no: '01',
      tag: '// compare',
      title: '기사 양면 대조',
      desc: '같은 날 같은 발표를 두고 매체마다 제목과 숫자가 어떻게 갈리는지 원문으로 맞댑니다.',
      fig: 'Fig. 01 — janus headline',
      action: 'press',
      plate: <JanusPlate/>,
    },
    {
      no: '02',
      tag: '// verify',
      title: '원문·공시 해부',
      desc: '기사 속 수치와 주장을 전자공시(OpenDART) 3개년 실적과 원문 인용 스팬으로 검증합니다.',
      fig: 'Fig. 02 — archival ledger',
      action: 'analysis',
      plate: <OwlLedgerPlate/>,
    },
    {
      no: '03',
      tag: '// cross-examine',
      title: '내 주장 논리 심문',
      desc: '가설의 숨은 전제를 드러내고 반증 자료와 공시 근거를 양쪽에 나란히 세웁니다.',
      fig: 'Fig. 03 — caliper & flame',
      action: 'claim',
      plate: <ScaleHandPlate/>,
    },
  ]

  return <section className="sketch-grid-section" aria-labelledby="sketch-grid-title">
    <div className="sketch-grid-head">
      <div>
        <span className="mono-kicker">{'// instruments'}</span>
        <h2 id="sketch-grid-title">세 가지 시선, <em>하나의 원문.</em></h2>
      </div>
      <p>제목의 온도 대신 원문·공시·반증의 좌표를 같은 도면 위에서 읽습니다.</p>
    </div>
    <div className="sketch-grid">
      {items.map(item => (
        <button key={item.no} type="button" className="sketch-card" onClick={() => onSelect(item.action)}>
          <div className="sketch-card-meta">
            <span>{item.no}</span>
            <span>{item.tag}</span>
          </div>
          <div className="sketch-card-copy">
            <strong>{item.title} <ArrowRight aria-hidden="true"/></strong>
            <p>{item.desc}</p>
          </div>
          <div className="sketch-card-art">
            {item.plate}
          </div>
          <span className="sketch-card-fig">{item.fig}</span>
        </button>
      ))}
    </div>
  </section>
}
