import { useEffect, useRef, useState, type CSSProperties, type ChangeEvent, type DragEvent } from 'react'
import { ArrowDown, Check, ChevronDown, CloudUpload, FileImage, FileText, FlaskConical, Trash2, X } from 'lucide-react'
import './upload-lab.css'

type Destination = 'faculty' | 'department' | 'students' | 'review'
type FilePhase = 'staged' | 'moving' | 'sorted'
type IntakeFile = { id: string; file: File; phase: FilePhase; slot: number; destination?: Destination; category?: string; demo?: boolean }

const LIMIT = 12
const GROUPS: { id: Destination; title: string; subtitle: string; mark: string }[] = [
  { id: 'faculty', title: 'Faculty', subtitle: 'Papers, patents & records', mark: 'F' },
  { id: 'department', title: 'Department', subtitle: 'Grants, circulars & reports', mark: 'D' },
  { id: 'students', title: 'Students', subtitle: 'Internships, projects & forms', mark: 'S' },
  { id: 'review', title: 'Needs review', subtitle: 'Unclear or sensitive scans', mark: '!' },
]

const EXAMPLES = [
  'Faculty_Patent_IoT_Sensor.pdf',
  'Department_Grant_Sanction.pdf',
  'Student_Internship_Certificate.pdf',
  'Student_Project_Report.pdf',
  'Unclear_Scan_024.pdf',
]

function classifyDemo(file: File): { destination: Destination; category: string } {
  const name = file.name.toLowerCase()
  if (/ufm|disciplin|confidential|unclear|unknown/.test(name)) return { destination: 'review', category: 'Manual review' }
  if (/grant|sanction|circular|notice|department|meeting|administrative/.test(name)) return { destination: 'department', category: /grant|sanction/.test(name) ? 'Grant sanction' : 'Department record' }
  if (/internship|scholarship|student|project.report|btech|b\.tech/.test(name)) return { destination: 'students', category: /internship/.test(name) ? 'Internship certificate' : /scholarship/.test(name) ? 'Scholarship' : 'Student project' }
  if (/patent|research|faculty|evaluation|paper/.test(name)) return { destination: 'faculty', category: /patent/.test(name) ? 'Patent' : 'Faculty record' }
  return { destination: 'review', category: 'Manual review' }
}

const sizeOf = (size: number) => size < 1024 * 1024 ? `${Math.max(1, Math.round(size / 1024))} KB` : `${(size / (1024 * 1024)).toFixed(1)} MB`
const pause = (ms: number) => new Promise<void>(resolve => window.setTimeout(resolve, ms))

export default function UploadLab() {
  const [files, setFiles] = useState<IntakeFile[]>([])
  const [running, setRunning] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [skipMotion, setSkipMotion] = useState(false)
  const [message, setMessage] = useState('Drop files here or load a sample batch.')
  const [landing, setLanding] = useState<Destination | null>(null)
  const [selectedBin, setSelectedBin] = useState<Destination | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const sceneRef = useRef<HTMLDivElement>(null)
  const mouthRef = useRef<HTMLDivElement>(null)
  const neckRef = useRef<HTMLDivElement>(null)
  const cardRefs = useRef(new Map<string, HTMLDivElement>())
  const binRefs = useRef(new Map<Destination, HTMLElement>())
  const aliveRef = useRef(true)
  const animationsRef = useRef<Animation[]>([])
  const staged = files.filter(item => item.phase === 'staged')
  const sorted = files.filter(item => item.phase === 'sorted')

  useEffect(() => () => { aliveRef.current = false; animationsRef.current.forEach(animation => animation.cancel()) }, [])

  function addFiles(input: FileList | File[], demo = false) {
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
        return { id: crypto.randomUUID(), file, phase: 'staged' as const, slot, demo }
      })
      return [...current, ...additions]
    })
    if (invalid || incoming.length > valid.length) setMessage(`${invalid} invalid file${invalid === 1 ? '' : 's'}; ${Math.max(0, incoming.length - invalid - valid.length)} over the ${LIMIT}-file display limit. Use PDF or images up to 25 MB.`)
    else if (valid.length) setMessage(`${valid.length} document${valid.length === 1 ? '' : 's'} ready. Dump to watch them travel through the funnel.`)
  }

  function loadExamples() {
    const examples = EXAMPLES.map(name => new File(['Preview document'], name, { type: 'application/pdf' }))
    addFiles(examples, true)
  }

  async function moveCard(item: IntakeFile, index: number) {
    const reducedMotion = skipMotion || window.matchMedia('(prefers-reduced-motion: reduce)').matches
    await pause(reducedMotion ? 0 : index * 145)
    if (!aliveRef.current) return
    const result = classifyDemo(item.file)
    const element = cardRefs.current.get(item.id)
    const scene = sceneRef.current
    const mouth = mouthRef.current
    const neck = neckRef.current
    const target = binRefs.current.get(result.destination)
    setFiles(current => current.map(entry => entry.id === item.id ? { ...entry, phase: 'moving' } : entry))
    if (element && scene && mouth && neck && target && !reducedMotion) {
      const from = element.getBoundingClientRect()
      const mouthBox = mouth.getBoundingClientRect()
      const neckBox = neck.getBoundingClientRect()
      const binBox = target.getBoundingClientRect()
      const startX = from.left + from.width / 2
      const startY = from.top + from.height / 2
      const mouthX = mouthBox.left + mouthBox.width / 2
      const mouthY = mouthBox.top + mouthBox.height / 2
      const neckX = neckBox.left + neckBox.width / 2
      const neckY = neckBox.top + neckBox.height / 2
      const endX = binBox.left + binBox.width / 2
      const endY = binBox.top + Math.min(128, binBox.height * .58)
      const orbit = Math.min(mouthBox.width * .25, 92)
      const frame = (x: number, y: number, scale: number, angle: number, opacity: number, offset: number) => ({ transform: `translate(${x - startX}px, ${y - startY}px) rotate(${angle}deg) scale(${scale})`, opacity, offset })
      const animation = element.animate([
        frame(startX, startY, 1, 0, 1, 0),
        frame(mouthX, mouthY, .8, -16, 1, .18),
        frame(mouthX + orbit, mouthY + 52, .72, 38, 1, .31),
        frame(mouthX - orbit * .76, mouthY + 112, .62, 170, 1, .45),
        frame(mouthX + orbit * .48, mouthY + 172, .5, 290, 1, .59),
        frame(neckX, neckY, .42, 360, 1, .73),
        frame(endX, endY, .55, 376, 1, .93),
        frame(endX, endY, .26, 380, 0, 1),
      ], { duration: 2500, easing: 'cubic-bezier(.42,.02,.45,1)', fill: 'forwards' })
      animationsRef.current.push(animation)
      try { await animation.finished } catch { /* Component was unmounted. */ }
      animationsRef.current = animationsRef.current.filter(entry => entry !== animation)
    }
    if (!aliveRef.current) return
    setLanding(result.destination)
    setFiles(current => current.map(entry => entry.id === item.id ? { ...entry, phase: 'sorted', ...result } : entry))
    setMessage(`${item.file.name} → ${GROUPS.find(group => group.id === result.destination)!.title} · ${result.category}`)
    window.setTimeout(() => { if (aliveRef.current) setLanding(current => current === result.destination ? null : current) }, 650)
  }

  async function dump() {
    if (!staged.length || running) return
    setRunning(true)
    setMessage(`Routing ${staged.length} document${staged.length === 1 ? '' : 's'} with the demo classifier…`)
    await Promise.all(staged.map(moveCard))
    if (aliveRef.current) { setRunning(false); setMessage(`Demo complete. ${staged.length} document${staged.length === 1 ? '' : 's'} collected below.`) }
  }

  const slot = (index: number): CSSProperties => ({ '--slot-x': `${[12, 29, 71, 88][index % 4]}%`, '--slot-y': `${23 + Math.floor(index / 4) * 25}%` } as CSSProperties)
  const onFileChange = (event: ChangeEvent<HTMLInputElement>) => { if (event.target.files) addFiles(event.target.files); event.target.value = '' }
  const onDrop = (event: DragEvent<HTMLDivElement>) => { event.preventDefault(); setDragging(false); if (event.dataTransfer.files.length) addFiles(event.dataTransfer.files) }

  return <div className="intake-page">
    <input ref={inputRef} className="visually-hidden" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" onChange={onFileChange}/>
    <header className="intake-heading">
      <div><span className="intake-kicker">DOCUMENT INTAKE <span className="intake-kicker-dot"/> DEMO MODE</span><h1>Drop. Sort. Discover.</h1></div>
      <div className="intake-header-actions"><button className="intake-example-button" disabled={running || files.filter(item => item.phase !== 'sorted').length >= LIMIT} onClick={loadExamples}><FlaskConical size={16}/> Try sample batch</button><button className="intake-add-button" disabled={running} onClick={() => inputRef.current?.click()}><CloudUpload size={17}/> Add documents</button></div>
    </header>
    <div className={`funnel-scene ${dragging ? 'is-dragging' : ''} ${running ? 'is-running' : ''}`} ref={sceneRef} onDragOver={event => { event.preventDefault(); if (!running) setDragging(true) }} onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false) }} onDrop={onDrop}>
      <div className="funnel-atmosphere" aria-hidden="true"/>
      <div className="stage-grid">{files.filter(item => item.phase !== 'sorted').map(item => <div key={item.id} className={`funnel-card ${item.phase === 'moving' ? 'is-moving' : ''}`} style={slot(item.slot)} ref={element => { if (element) cardRefs.current.set(item.id, element); else cardRefs.current.delete(item.id) }}><span className="funnel-file-icon">{/\.pdf$/i.test(item.file.name) ? <FileText size={19}/> : <FileImage size={19}/>}</span><span className="funnel-file-info"><strong title={item.file.name}>{item.file.name}</strong><small>{item.demo ? 'Sample · ' : ''}{sizeOf(item.file.size)}</small></span>{item.phase === 'staged' && <button aria-label={`Remove ${item.file.name}`} onClick={() => setFiles(current => current.filter(entry => entry.id !== item.id))}><X size={14}/></button>}</div>)}</div>
      <div className="funnel-art" aria-hidden="true"><div className="funnel-back-glow"/><div className="funnel-glass"><span className="funnel-shine"/><span className="funnel-orbit orbit-one"/><span className="funnel-orbit orbit-two"/><span className="funnel-orbit orbit-three"/><span className="funnel-scan"/></div><div className="funnel-rim" ref={mouthRef}><span/></div><div className="funnel-neck" ref={neckRef}><span/></div><div className="funnel-base"/></div>
      {!files.some(item => item.phase !== 'sorted') && !running && <div className="funnel-empty-hint"><CloudUpload size={17}/><span>Drag PDFs or images here</span></div>}
      {dragging && <div className="funnel-drop-cover"><CloudUpload size={33}/><strong>Release to stage files</strong></div>}
    </div>
    <div className="intake-console"><div className="intake-console-left"><span className={`intake-live-dot ${running ? 'working' : ''}`}/><span className="intake-message" role="status">{message}</span></div><div className="intake-console-right"><span className="intake-count">{staged.length} staged <b>·</b> {sorted.length} sorted</span>{staged.length > 0 && <button className="intake-clear-button" disabled={running} onClick={() => { setFiles(current => current.filter(item => item.phase === 'sorted')); setMessage('Stage cleared.') }} aria-label="Clear staged documents"><Trash2 size={16}/></button>}<label className="intake-motion-toggle"><input type="checkbox" checked={skipMotion} onChange={event => setSkipMotion(event.target.checked)}/> Skip motion</label><button className="intake-dump-button" disabled={!staged.length || running} onClick={() => void dump()}><ArrowDown size={17}/>{running ? 'Sorting…' : `Dump ${staged.length}`}</button></div></div>
    <div className="collection-grid">{GROUPS.map(group => { const collected = sorted.filter(item => item.destination === group.id); return <button type="button" key={group.id} className={`collection-bin bin-${group.id} ${landing === group.id ? 'is-landing' : ''} ${selectedBin === group.id ? 'is-selected' : ''}`} ref={element => { if (element) binRefs.current.set(group.id, element); else binRefs.current.delete(group.id) }} aria-expanded={selectedBin === group.id} onClick={() => setSelectedBin(current => current === group.id ? null : group.id)}><span className="bin-heading"><strong>{group.title}</strong><small>{collected.length.toString().padStart(2, '0')}</small></span><span className="bin-cylinder" aria-hidden="true"><span className="bin-back-rim"/><span className="bin-wall"/><span className="bin-paper-stack">{collected.slice(-6).map((item, index) => <span className="stack-paper" key={item.id} style={{ '--paper-index': index } as CSSProperties}><FileText size={13}/></span>)}</span><span className="bin-front-glass"/><span className="bin-front-rim"/><span className="bin-floor"/></span><span className="bin-footer"><span>{collected.length ? `${collected.length} document${collected.length === 1 ? '' : 's'} collected` : 'Awaiting documents'}</span><ChevronDown size={16}/></span></button> })}</div>
    {selectedBin && <div className="bin-drawer"><div className="bin-drawer-head"><strong>{GROUPS.find(group => group.id === selectedBin)!.title} documents</strong><button aria-label="Close container details" onClick={() => setSelectedBin(null)}><X size={17}/></button></div>{sorted.filter(item => item.destination === selectedBin).length ? sorted.filter(item => item.destination === selectedBin).map(item => <div className="bin-drawer-file" key={item.id}><FileText size={17}/><span><strong>{item.file.name}</strong><small>{item.category}</small></span><Check size={15}/></div>) : <p>Documents will appear here when they arrive.</p>}</div>}
    <footer className="intake-footnote"><FlaskConical size={14}/> Demo routing uses filenames. Real results will come from the backend.</footer>
  </div>
}
