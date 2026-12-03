import { useEffect, useRef, useState, type CSSProperties, type ChangeEvent, type DragEvent } from 'react'
import { ArrowDown, Check, ChevronDown, CloudUpload, FileImage, FileText, Trash2, X } from 'lucide-react'
import './upload-lab.css'

type Destination = 'faculty' | 'department' | 'students' | 'review'
type FilePhase = 'staged' | 'moving' | 'sorted'
type IntakeFile = { id: string; file: File; phase: FilePhase; slot: number; destination?: Destination; category?: string; job?: string; error?: string }

const LIMIT = 12
const GROUPS: { id: Destination; title: string; subtitle: string; mark: string }[] = [
  { id: 'faculty', title: 'Faculty', subtitle: 'Papers, patents & records', mark: 'F' },
  { id: 'department', title: 'Department', subtitle: 'Grants, circulars & reports', mark: 'D' },
  { id: 'students', title: 'Students', subtitle: 'Internships, projects & forms', mark: 'S' },
  { id: 'review', title: 'Needs review', subtitle: 'Unclear or sensitive scans', mark: '!' },
]

const api = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api').replace(/\/$/, '')
type Result = { destination: Destination; category: string }

const sizeOf = (size: number) => size < 1024 * 1024 ? `${Math.max(1, Math.round(size / 1024))} KB` : `${(size / (1024 * 1024)).toFixed(1)} MB`
const pause = (ms: number) => new Promise<void>(resolve => window.setTimeout(resolve, ms))

export default function UploadLab() {
  const [files, setFiles] = useState<IntakeFile[]>([])
  const [running, setRunning] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [skipMotion, setSkipMotion] = useState(false)
  const [message, setMessage] = useState('Ready')
  const [landing, setLanding] = useState<Destination | null>(null)
  const [selectedBin, setSelectedBin] = useState<Destination | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const sceneRef = useRef<HTMLDivElement>(null)
  const [token, setToken] = useState('')
  const [loginOpen, setLoginOpen] = useState(false)
  const controller = useRef(new AbortController())
  const neckRef = useRef<HTMLDivElement>(null)
  const collectionRef = useRef<HTMLDivElement>(null)
  const cardRefs = useRef(new Map<string, HTMLDivElement>())
  const binRefs = useRef(new Map<Destination, HTMLElement>())
  const aliveRef = useRef(true)
  const animationsRef = useRef<Animation[]>([])
  const staged = files.filter(item => item.phase === 'staged')
  const sorted = files.filter(item => item.phase === 'sorted')

  useEffect(() => () => { aliveRef.current = false; controller.current.abort(); animationsRef.current.forEach(animation => animation.cancel()) }, [])

  function addFiles(input: FileList | File[]) {
    if (running) return
    const incoming = Array.from(input)
    const room = LIMIT - files.filter(item => item.phase !== 'sorted').length
    let invalid = 0
    const valid = incoming.filter(file => {
      const okay = /\.(pdf|png|jpe?g|tiff?|webp)$/i.test(file.name) && file.size <= 25 * 1024 * 1024
      if (!okay) invalid++
      return okay
    }).slice(0, Math.max(room, 0))
    setFiles(current => {
      const occupied = new Set(current.filter(item => item.phase !== 'sorted').map(item => item.slot))
      const additions = valid.map(file => {
        const slot = Array.from({ length: LIMIT }, (_, index) => index).find(index => !occupied.has(index))!
        occupied.add(slot)
        return { id: crypto.randomUUID(), file, phase: 'staged' as const, slot }
      })
      return [...current, ...additions]
    })
    if (invalid || incoming.length > valid.length) setMessage(`${invalid} invalid file${invalid === 1 ? '' : 's'}; ${Math.max(0, incoming.length - invalid - valid.length)} over the ${LIMIT}-file display limit. Use PDF or images up to 25 MB.`)
    else if (valid.length) setMessage(`${valid.length} ready`)
  }

  async function request(path: string, options: RequestInit, bearer: string) {
    const response = await fetch(api + path, {
      ...options, signal: controller.current.signal,
      headers: { ...options.headers, ...(bearer && { Authorization: 'Bearer ' + bearer }) },
    })
    const data = await response.json()
    if (response.status === 401) setToken('')
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Request failed')
    return data
  }

  async function deliverCard(item: IntakeFile, index: number, reducedMotion: boolean, result: Result) {
    if (!aliveRef.current) return
    const target = binRefs.current.get(result.destination)
    if (target && !reducedMotion) {
      const binBox = target.getBoundingClientRect()
      const arrival = document.createElement('div')
      arrival.className = 'delivery-card'
      arrival.textContent = item.file.name
      arrival.setAttribute('aria-hidden', 'true')
      document.body.appendChild(arrival)
      const outlet = neckRef.current?.getBoundingClientRect()
      const startX = outlet ? outlet.left + outlet.width / 2 : window.innerWidth / 2
      const startY = Math.max(-15, outlet?.bottom ?? 0)
      const endX = binBox.left + binBox.width / 2
      const endY = binBox.top + Math.min(130, binBox.height * .58)
      const animation = arrival.animate([
        { left: `${startX}px`, top: `${startY}px`, opacity: 0, transform: 'translate(-50%,-50%) scale(.6) rotate(-12deg)', offset: 0 },
        { left: `${startX}px`, top: `${startY + 50}px`, opacity: 1, transform: 'translate(-50%,-50%) scale(1) rotate(0deg)', offset: .15 },
        { left: `${endX}px`, top: `${endY - 35}px`, opacity: 1, transform: `translate(-50%,-50%) scale(.82) rotate(${index % 2 ? -9 : 9}deg)`, offset: .82 },
        { left: `${endX}px`, top: `${endY}px`, opacity: 0, transform: 'translate(-50%,-50%) scale(.55) rotate(0deg)', offset: 1 },
      ], { duration: 790, easing: 'cubic-bezier(.3,.04,.35,1)', fill: 'forwards' })
      animationsRef.current.push(animation)
      try { await animation.finished } catch { /* Component was unmounted. */ }
      animationsRef.current = animationsRef.current.filter(entry => entry !== animation)
      arrival.remove()
    }
    if (!aliveRef.current) return
    setLanding(result.destination)
    setFiles(current => current.map(entry => entry.id === item.id ? { ...entry, phase: 'sorted', ...result } : entry))
    setMessage(`${item.file.name} → ${GROUPS.find(group => group.id === result.destination)!.title} · ${result.category}`)
    window.setTimeout(() => { if (aliveRef.current) setLanding(current => current === result.destination ? null : current) }, 650)
  }

  async function dump(bearer = token) {
    if (!staged.length || running) return
    if (!bearer) { setLoginOpen(true); requestAnimationFrame(() => document.querySelector<HTMLInputElement>('.intake-login input')?.focus()); return }
    setLoginOpen(false)
    setRunning(true)
    const reduced = skipMotion || matchMedia('(prefers-reduced-motion: reduce)').matches
    window.scrollBy({ top: -100, behavior: reduced ? 'instant' : 'smooth' })
    const outcomes: { item: IntakeFile; result: Result }[] = []
    const batch = staged.map(file => ({ ...file }))
    const update = (id: string, patch: Partial<IntakeFile>) =>
      setFiles(current => current.map(file => file.id === id ? { ...file, ...patch } : file))
    const fail = (item: IntakeFile, reason: unknown) => update(item.id, {
      phase: 'staged', error: reason instanceof Error ? reason.message : String(reason),
    })
    try {
      setMessage('Uploading…')
      const fresh = batch.filter(item => !item.job)
      if (fresh.length) {
        const form = new FormData()
        fresh.forEach(item => form.append('files', item.file))
        const { items } = await request('/documents/upload', { method: 'POST', body: form }, bearer)
        fresh.forEach((item, i) => {
          const receipt = items[i]
          if (!receipt?.job_id) { fail(item, receipt?.error_message || 'Upload rejected'); return }
          item.job = receipt.job_id
          update(item.id, { job: item.job, error: undefined })
        })
      }
      setMessage('Processing…')
      await Promise.all(batch.filter(item => item.job).map(async item => {
        update(item.id, { phase: 'moving', error: undefined })
        try {
          while (aliveRef.current) {
            const job = await request('/jobs/' + item.job, {}, bearer)
            if (job.status === 'FAILED') { update(item.id, { job: undefined }); throw new Error(job.error_message || 'Processing failed') }
            if (job.status === 'COMPLETED') {
              const doc = await request('/documents/' + job.document_id, {}, bearer)
              const groups: Record<string, Destination> = { STUDENT: 'students', FACULTY: 'faculty', DEPARTMENT: 'department' }
              outcomes.push({ item, result: { destination: doc.status === 'NEEDS_REVIEW' ? 'review' : groups[doc.group] || 'review', category: doc.category } })
              break
            }
            await pause(1000)
          }
        } catch (error) { if (aliveRef.current) fail(item, error) }
      }))
      if (!aliveRef.current) return
      if (outcomes.length) {
        setMessage('Collecting…')
        collectionRef.current?.scrollIntoView({ behavior: reduced ? 'instant' : 'smooth', block: 'center' })
        if (!reduced) await pause(800)
        for (const [index, entry] of outcomes.entries()) await deliverCard(entry.item, index, reduced, entry.result)
      }
      setMessage(outcomes.length + ' collected' + (outcomes.length < batch.length ? ' · Check remaining files' : ''))
    } catch (error) {
      if (aliveRef.current) setMessage(error instanceof Error ? error.message : 'Upload failed')
    } finally { if (aliveRef.current) setRunning(false) }
  }

  const slot = (index: number): CSSProperties => ({ '--slot-x': `${[12, 29, 71, 88][index % 4]}%`, '--slot-y': `${23 + Math.floor(index / 4) * 25}%` } as CSSProperties)
  const onFileChange = (event: ChangeEvent<HTMLInputElement>) => { if (event.target.files) addFiles(event.target.files); event.target.value = '' }
  const onDrop = (event: DragEvent<HTMLDivElement>) => { event.preventDefault(); setDragging(false); if (event.dataTransfer.files.length) addFiles(event.dataTransfer.files) }

  return <div className="intake-page">
    <input ref={inputRef} className="visually-hidden" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" onChange={onFileChange}/>
    <header className="intake-heading">
      <h1>Drop. Sort. Discover.</h1>
      <div className="intake-header-actions"><button className="intake-add-button" disabled={running} onClick={() => inputRef.current?.click()}><CloudUpload size={17}/> Add documents</button></div>
    </header>
    {loginOpen && <form className="intake-login" onSubmit={async event => {
      event.preventDefault()
      const form = new FormData(event.currentTarget)
      try {
        const auth = await request('/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(Object.fromEntries(form)) }, '')
        setToken(auth.access_token)
        await dump(auth.access_token)
      } catch (error) { setMessage(error instanceof Error ? error.message : 'Sign-in failed') }
    }}>
      <strong>Sign in to upload</strong>
      <input name="username" aria-label="Username" placeholder="Username" autoComplete="username" required/>
      <input name="password" aria-label="Password" placeholder="Password" type="password" autoComplete="current-password" required/>
      <button>Sign in and upload</button><button type="button" onClick={() => setLoginOpen(false)}>Cancel</button>
      <span role="status">{message}</span>
    </form>}
    <div className={`funnel-scene ${dragging ? 'is-dragging' : ''} ${running ? 'is-running' : ''}`} ref={sceneRef} role="group" aria-label="Drop documents into the funnel" onDragOver={event => { event.preventDefault(); if (!running) setDragging(true) }} onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false) }} onDrop={onDrop}>
      <div className="funnel-atmosphere" aria-hidden="true"/>
      <div className="stage-grid">{files.filter(item => item.phase !== 'sorted').map(item => <div key={item.id} className={`funnel-card ${item.phase === 'moving' ? 'is-moving' : ''}`} style={{ ...slot(item.slot), '--index': item.slot } as CSSProperties} ref={element => { if (element) cardRefs.current.set(item.id, element); else cardRefs.current.delete(item.id) }}><span className="funnel-file-icon">{/\.pdf$/i.test(item.file.name) ? <FileText size={19}/> : <FileImage size={19}/>}</span><span className="funnel-file-info"><strong title={item.file.name}>{item.file.name}</strong><small>{item.error || sizeOf(item.file.size)}</small></span>{item.phase === 'staged' && !running && <button aria-label={`Remove ${item.file.name}`} onClick={() => setFiles(current => current.filter(entry => entry.id !== item.id))}><X size={14}/></button>}</div>)}</div>
      <div className="ingestion-machine" aria-hidden="true">
        <svg width="0" height="0" aria-hidden="true"><defs><clipPath id="intake-profile" clipPathUnits="objectBoundingBox"><path d="M0 0 H1 C.91 .24 .7 .49 .61 .68 S.54 .89 .54 1 H.46 C.46 .88 .46 .81 .39 .68 S.09 .24 0 0Z"/></clipPath></defs></svg>
        <div className="intake-throat"/><div className="intake-aperture"><div className="aperture-depth"/><div className="aperture-track"/><div className="rotor-space"><div className="rotor-wheel"/></div></div>
        <div className="machine-outlet" ref={neckRef}/>
      </div>
      <button className="aperture-upload" disabled={!staged.length || running} onClick={() => void dump()}><ArrowDown size={16}/>{running ? 'Processing…' : 'Upload'}</button>
      {dragging && <div className="funnel-drop-cover"><CloudUpload size={33}/><strong>Release to stage files</strong></div>}
    </div>
    <div className="intake-console"><div className="intake-console-left"><span className={`intake-live-dot ${running ? 'working' : ''}`}/><span className="intake-message" role="status">{message}</span></div><div className="intake-console-right"><span className="intake-count">{staged.length} staged <b>·</b> {sorted.length} sorted</span>{staged.length > 0 && <button className="intake-clear-button" disabled={running} onClick={() => { setFiles(current => current.filter(item => item.phase === 'sorted')); setMessage('Stage cleared.') }} aria-label="Clear staged documents"><Trash2 size={16}/></button>}<label className="intake-motion-toggle"><input type="checkbox" checked={skipMotion} onChange={event => setSkipMotion(event.target.checked)}/> Skip motion</label></div></div>
    <div className="collection-grid" ref={collectionRef}>{GROUPS.map(group => { const collected = sorted.filter(item => item.destination === group.id); return <button type="button" key={group.id} className={`collection-bin bin-${group.id} ${landing === group.id ? 'is-landing' : ''} ${selectedBin === group.id ? 'is-selected' : ''}`} ref={element => { if (element) binRefs.current.set(group.id, element); else binRefs.current.delete(group.id) }} aria-expanded={selectedBin === group.id} onClick={() => setSelectedBin(current => current === group.id ? null : group.id)}><span className="bin-heading"><strong>{group.title}</strong><small>{collected.length.toString().padStart(2, '0')}</small></span><span className="bin-cylinder" aria-hidden="true"><span className="bin-back-rim"/><span className="bin-wall"/><span className="bin-paper-stack">{collected.slice(-6).map((item, index) => <span className="stack-paper" key={item.id} style={{ '--paper-index': index } as CSSProperties}><FileText size={13}/></span>)}</span><span className="bin-front-glass"/><span className="bin-front-rim"/><span className="bin-floor"/></span><span className="bin-footer"><span>{collected.length ? `${collected.length} document${collected.length === 1 ? '' : 's'} collected` : 'Awaiting documents'}</span><ChevronDown size={16}/></span></button> })}</div>
    {selectedBin && <div className="bin-drawer"><div className="bin-drawer-head"><strong>{GROUPS.find(group => group.id === selectedBin)!.title} documents</strong><button aria-label="Close container details" onClick={() => setSelectedBin(null)}><X size={17}/></button></div>{sorted.filter(item => item.destination === selectedBin).length ? sorted.filter(item => item.destination === selectedBin).map(item => <div className="bin-drawer-file" key={item.id}><FileText size={17}/><span><strong>{item.file.name}</strong><small>{item.category}</small></span><Check size={15}/></div>) : <p>Documents will appear here when they arrive.</p>}</div>}
  </div>
}
