import { MotionConfig } from 'framer-motion'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter } from 'react-router-dom'
import App from './App'
import './styles/global.css'
import './styles/next-time.css'
import '@fontsource-variable/archivo/wdth.css'
import './styles/ledger.css'
import './styles/motion.css'

import { initRuntime, isLiteMode } from './services/runtime'

void initRuntime().finally(() =>
  createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {/* en escritorio remoto, sin animaciones */}
    <MotionConfig reducedMotion={isLiteMode ? 'always' : 'user'}>
      <HashRouter>
        <App />
      </HashRouter>
    </MotionConfig>
  </StrictMode>,
  ),
)
