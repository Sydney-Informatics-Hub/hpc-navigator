import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { startLive } from './lib/live'
import { applyTheme, savedTheme } from './lib/theme'

const root = document.getElementById('root')
if (!root) throw new Error('index.html has no #root element')

applyTheme(savedTheme())
startLive()

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
