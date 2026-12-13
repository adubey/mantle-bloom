import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import Viewer from './Viewer.tsx'
import NotFound from './NotFound.tsx'

const RangeApp = lazy(() => import('./range/RangeApp.tsx'))
const LessonsApp = lazy(() => import('./lessons/LessonsApp.tsx'))
const JoinApp = lazy(() => import('./classroom/JoinPage.tsx'))
const TeacherApp = lazy(() => import('./classroom/TeacherPage.tsx'))

// The server serves this same bundle at every non-API path (backend/app/main.py's
// mount_frontend); /view is the logged-out page, with /demo/view for a local preview, and
// /range is the mountain-range view, and /lessons the teaching pages (#1225), /teacher the teacher's class page and /join the student's (#1236).
const path = window.location.pathname.replace(/\/+$/, '') || '/'
const isViewer = path === '/view' || path === '/demo/view'
const isApp = path === '/'
const isJoin = path === '/join'
const isTeacher = path === '/teacher'
const isLessons = path === '/lessons' || path.startsWith('/lessons/')

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {isJoin ? <Suspense><JoinApp /></Suspense> : isTeacher ? <Suspense><TeacherApp /></Suspense> : path === '/range' ? <Suspense><RangeApp /></Suspense> : isLessons ? <Suspense><LessonsApp /></Suspense> : isViewer ? <Viewer /> : isApp ? <App /> : <NotFound />}
  </StrictMode>,
)
