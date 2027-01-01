import { motion, useMotionValue, useReducedMotion, useSpring } from 'motion/react'
import tower from '../watchprint.webp'
import './Watchprint.css'

// A restrained plate shift preserves the registration marks at the edges.
const TRAVEL = 9
const GRID = 16
const springs = { plate: { stiffness: 135, damping: 24 }, light: { stiffness: 72, damping: 19 } }
const pixels = Array.from({length: 220}, (_,i) => ({
  x: (i * 157 + i * i * 43) % 623,
  y: (i * 71 + i * i * 23) % 533,
  size: 2 + (i * 37 % 11),
}))

export default function Watchprint({auditing,paused}:{auditing:boolean;paused:boolean}) {
  const x = useMotionValue(0)
  const y = useMotionValue(0)
  const printX = useSpring(x,springs.plate)
  const printY = useSpring(y,springs.plate)
  const lightX = useSpring(x,springs.light)
  const cellX = useMotionValue(0)
  const cellY = useMotionValue(0)
  const reduce = useReducedMotion()
  const still = reduce || paused
  return <div className="observation" aria-hidden="true" data-paused={paused} data-audit={auditing}
    onPointerMove={event=>{
      if(still || event.pointerType==='touch') return
      const rect=event.currentTarget.getBoundingClientRect()
      const u=(event.clientX-rect.left)/rect.width
      const v=(event.clientY-rect.top)/rect.height
      x.set((u-.5)*TRAVEL*2)
      y.set((v-.5)*TRAVEL*2)
      cellX.set(Math.floor(u*640/GRID)*GRID)
      cellY.set(Math.floor(v*560/GRID)*GRID)
    }} onPointerLeave={()=>{x.set(0);y.set(0)}}>
    <svg className="landscape sights" viewBox="0 0 640 560">
      <defs>
        <pattern id="register" width={GRID} height={GRID} patternUnits="userSpaceOnUse">
          <circle cx="1" cy="1" r="0.8" fill="currentColor"/>
        </pattern>
        <clipPath id="horizon"><path d="M0 0H640V560H590V265L506 235L480 197L575 142L424 52L364 30L231 55L70 148L0 190Z"/></clipPath>
      </defs>
      <rect x="0" y="0" width="640" height="560" opacity=".24" fill="url(#register)"/>
      <g stroke="currentColor" strokeWidth=".7" opacity=".4" fill="none">
        <path d="M0 145H640M16 406H640M95 0V528M545 0V544"/>
        <circle cx="320" cy="273" r="236" strokeDasharray="3 5"/>
      </g>
      <g clipPath="url(#horizon)">
        <motion.g style={still?undefined:{x:lightX}}>
          <circle className="signal-sun" cx="479" cy="116" r="87"/>
        </motion.g>
      </g>
      <g className="dust">
        {pixels.map(({x,y,size},i)=><rect key={i} x={x} y={y} width={size} height={size}/>)}
      </g>
      <path d="M86 145h18m-9-9v18m441-9h18m-9-9v18M86 406h18m-9-9v18m441-9h18m-9-9v18"
        stroke="currentColor" strokeWidth="1.4"/>
    </svg>
    <motion.img className="plate" src={tower} alt="" width="1280" height="1120" fetchPriority="high"
      draggable={false} style={still?undefined:{x:printX,y:printY}}/>
    {!still && <svg className="landscape sights finder-cell" viewBox="0 0 640 560">
      <motion.g style={{x:cellX,y:cellY}} fill="var(--signal)">
        <rect width={GRID} height={GRID}/>
        <path d="M-32 8H-6M22 8H48M8-32V-6M8 22V48" stroke="var(--signal)" fill="none"/>
      </motion.g>
    </svg>}
  </div>
}
