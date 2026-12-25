import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import './index.css'
import Archive from './pages/Archive.jsx'
import Call from './pages/Call.jsx'
import Setup from './pages/Setup.jsx'
import Story from './pages/Story.jsx'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Navigate to="/setup" replace />} />
        <Route path="/setup" element={<Setup />} />
        <Route path="/call/:callId" element={<Call />} />
        <Route path="/archive" element={<Archive />} />
        <Route path="/story/:storyId" element={<Story />} />
      </Routes>
    </BrowserRouter>
  </StrictMode>,
)
