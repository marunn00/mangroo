import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './paper.css'
import './visual.css'
import App from './App.tsx'
import { paletteClass } from './paper.stylex'

document.documentElement.classList.add(...paletteClass.split(' '))
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => {})
}
