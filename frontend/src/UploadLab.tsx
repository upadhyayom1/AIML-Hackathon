import { useEffect, useRef, useState, type CSSProperties, type ChangeEvent, type DragEvent } from 'react'
import { ArrowDown, Check, CloudUpload, FileImage, FileText, FlaskConical, RotateCcw, ShieldAlert, Sparkles, Trash2, X } from 'lucide-react'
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
  const [message, setMessage] = useState('Add documents or load the sample batch to see the sorting flow.')
  const [landing, setLanding] = useState<Destination | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const sceneRef = useRef<HTMLDivElement>(null)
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
    await pause(index * 140)
    if (!aliveRef.current) return
    const result = classifyDemo(item.file)
    const element = cardRefs.current.get(item.id)
    const scene = sceneRef.current
    const target = binRefs.current.get(result.destination)
    setFiles(current => current.map(entry => entry.id === item.id ? { ...entry, phase: 'moving' } : entry))
    if (element && scene && target && !skipMotion && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      const from = element.getBoundingClientRect()
      const sceneBox = scene.getBoundingClientRect()
      const binBox = target.getBoundingClientRect()
      const startX = from.left + from.width / 2
      const startY = from.top + from.height / 2
      const mouthX = sceneBox.left + sceneBox.width / 2
      const mouthY = sceneBox.top + (window.innerWidth <= 760 ? sceneBox.height - 290 : 147)
      const neckY = sceneBox.top + (window.innerWidth <= 760 ? sceneBox.height - 78 : 425)
      const endX = binBox.left + binBox.width / 2
      const endY = binBox.top + Math.min(82, binBox.height / 2)
      const frame = (x: number, y: number, scale: number, opacity: number, offset: number) => ({ transform: `translate(${x - startX}px, ${y - startY}px) scale(${scale})`, opacity, offset })
      const animation = element.animate([
        frame(startX, startY, 1, 1, 0),
        frame(mouthX, mouthY, .82, 1, .28),
        frame(mouthX, neckY, .48, 1, .62),
        frame(endX, endY, .58, 1, .9),
        frame(endX, endY, .32, 0, 1),
      ], { duration: 1750, easing: 'cubic-bezier(.37,.02,.35,1)', fill: 'forwards' })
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

  const slot = (index: number): CSSProperties => ({ '--slot-x': `${[13, 29, 71, 87][index % 4]}%`, '--slot-y': `${19 + Math.floor(index / 4) * 20}%` } as CSSProperties)
  const onFileChange = (event: ChangeEvent<HTMLInputElement>) => { if (event.target.files) addFiles(event.target.files); event.target.value = '' }
  const onDrop = (event: DragEvent<HTMLDivElement>) => { event.preventDefault(); setDragging(false); if (event.dataTransfer.files.length) addFiles(event.dataTransfer.files) }

  return <div className="intake-page">
    <div className="intake-heading"><div><div className="eyebrow">DOCUMENT PROCESSING LAB</div><h1>Document intake</h1><p>Drop a batch into the funnel. Watch each file find its destination.</p></div><span className="intake-demo-badge"><FlaskConical size={15}/> DEMO CLASSIFIER</span></div>
    <div className="intake-topline"><div className="intake-steps"><span><i>01</i> Stage documents</span><b/><span><i>02</i> Dump into intake</span><b/><span><i>03</i> Collect by category</span></div><div className="intake-options"><label><input type="checkbox" checked={skipMotion} onChange={event => setSkipMotion(event.target.checked)}/> Skip animations</label></div></div>
    <input ref={inputRef} className="visually-hidden" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" onChange={onFileChange}/>
    <div className={`funnel-scene ${dragging ? 'is-dragging' : ''} ${running ? 'is-running' : ''}`} ref={sceneRef} onDragOver={event => { event.preventDefault(); if (!running) setDragging(true) }} onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false) }} onDrop={onDrop}>
      <div className="scene-grain"/><div className="scene-glow"/>
      <div className="funnel-art" aria-hidden="true"><div className="funnel-halo"/><div className="funnel-rim"><span/></div><div className="funnel-glass"><span className="funnel-ring ring-a"/><span className="funnel-ring ring-b"/><span className="funnel-ring ring-c"/><div className="funnel-core"><Sparkles size={22}/></div></div><div className="funnel-neck"><span/></div><div className="funnel-base"/></div>
      <div className="funnel-caption"><span>INTAKE CHAMBER</span><strong>{running ? 'Sorting documents' : 'Ready for documents'}</strong><small>{running ? 'Following each file to its destination' : 'PDF and image files · up to 12 at a time'}</small></div>
      <div className="stage-grid">{files.filter(item => item.phase !== 'sorted').map(item => <div key={item.id} className={`funnel-card ${item.phase === 'moving' ? 'is-moving' : ''}`} style={slot(item.slot)} ref={element => { if (element) cardRefs.current.set(item.id, element); else cardRefs.current.delete(item.id) }}><span className="funnel-file-icon">{/\.(pdf)$/i.test(item.file.name) ? <FileText size={20}/> : <FileImage size={20}/>}</span><span className="funnel-file-info"><strong title={item.file.name}>{item.file.name}</strong><small>{item.demo ? 'Sample · ' : ''}{sizeOf(item.file.size)}</small></span>{item.phase === 'staged' && <button aria-label={`Remove ${item.file.name}`} onClick={() => setFiles(current => current.filter(entry => entry.id !== item.id))}><X size={14}/></button>}</div>)}</div>
      {!files.some(item => item.phase !== 'sorted') && !running && <div className="funnel-empty-hint"><CloudUpload size={18}/> Drag files anywhere into this space</div>}
      {dragging && <div className="funnel-drop-cover"><CloudUpload size={34}/><strong>Release to stage documents</strong></div>}
    </div>
    <div className="intake-actions"><div><button className="intake-add-button" disabled={running} onClick={() => inputRef.current?.click()}><CloudUpload size={17}/> Add documents</button><button className="intake-example-button" disabled={running || files.filter(item => item.phase !== 'sorted').length >= LIMIT} onClick={loadExamples}><FlaskConical size={16}/> Load sample batch</button>{staged.length > 0 && <button className="intake-clear-button" disabled={running} onClick={() => { setFiles(current => current.filter(item => item.phase === 'sorted')); setMessage('Staged documents cleared.') }}><Trash2 size={16}/> Clear staged</button>}</div><button className="intake-dump-button" disabled={!staged.length || running} onClick={() => void dump()}><ArrowDown size={18}/>{running ? 'Sorting batch…' : `Dump ${staged.length} document${staged.length === 1 ? '' : 's'}`}</button></div>
    <div className="intake-status" role="status"><span className={running ? 'working' : ''}>{running ? <RotateCcw size={16}/> : sorted.length ? <Check size={16}/> : <Sparkles size={16}/>}</span><p>{message}</p><strong>{staged.length} staged · {sorted.length} collected</strong></div>
    <div className="collection-heading"><div><div className="eyebrow">SORTED DESTINATIONS</div><h2>Collection containers</h2><p>Each arrived document appears in its assigned container.</p></div><span>{sorted.length} collected</span></div>
    <div className="collection-grid">{GROUPS.map(group => { const collected = sorted.filter(item => item.destination === group.id); return <section key={group.id} className={`collection-bin bin-${group.id} ${landing === group.id ? 'is-landing' : ''}`} ref={element => { if (element) binRefs.current.set(group.id, element); else binRefs.current.delete(group.id) }}><div className="bin-top"><span className="bin-mark">{group.id === 'review' ? <ShieldAlert size={19}/> : group.mark}</span><span className="bin-count">{collected.length}</span></div><h3>{group.title}</h3><p>{group.subtitle}</p><div className="bin-contents">{collected.length ? collected.map(item => <div className="bin-file" key={item.id}><FileText size={16}/><span><strong title={item.file.name}>{item.file.name}</strong><small>{item.category}</small></span><Check size={14}/></div>) : <div className="bin-empty">Awaiting documents</div>}</div></section> })}</div>
    <p className="intake-disclaimer"><FlaskConical size={15}/> Destinations in this preview come from filename-based dummy rules. Replace the demo classifier with backend results before using real document categories.</p>
  </div>
}
