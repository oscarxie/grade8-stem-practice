import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import katex from 'katex'
import renderMathInElement from 'katex/contrib/auto-render'
import {
  ArrowRight, Atom, BookOpen, Check, ChevronDown, ChevronLeft,
  ChevronRight, CircleAlert, FlaskConical, GitBranch, Leaf, ListChecks,
  Menu, NotebookPen, Pi, X,
} from 'lucide-react'
import 'katex/dist/katex.min.css'
import './styles.css'

const SUBJECTS = [
  { id: 'math', label: '八年级数学', icon: Pi },
  { id: 'physics', label: '八年级物理', icon: Atom },
  { id: 'biology', label: '八年级生物', icon: Leaf },
]
const TYPES = { single_choice: '单选题', multiple_choice: '多选题', free_response: '文字题' }
const API = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')
const DELIMITERS = [
  { left: '$$', right: '$$', display: true },
  { left: '\\[', right: '\\]', display: true },
  { left: '\\(', right: '\\)', display: false },
  { left: '$', right: '$', display: false },
]

async function api(path, options) {
  const response = await fetch(API + '/api' + path, options)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : '请求失败，请确认本地服务已启动。')
  }
  return response.json()
}

const loadCatalog = (_, signal) => api('/catalog', { signal })

async function loadLesson(id, signal) {
  const encoded = encodeURIComponent(id)
  const [cards, quiz] = await Promise.all([
    api('/section/' + encoded, { signal }),
    api('/quiz/' + encoded, { signal }),
  ])
  return { ...cards, questions: quiz.questions }
}

function useResource(key, loader) {
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState(null)
  useEffect(() => {
    if (!key) return
    const controller = new AbortController()
    loader(key, controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setResult({ key, attempt, data })
      },
      (error) => {
        if (!controller.signal.aborted) {
          setResult({ key, attempt, error: error.message === 'Failed to fetch' ? '无法连接本地题库。' : error.message })
        }
      },
    )
    return () => controller.abort()
  }, [key, loader, attempt])
  return {
    ...(result && result.key === key && result.attempt === attempt ? result : {}),
    retry: () => setAttempt((value) => value + 1),
  }
}

function MathText({ text, as: Element = 'span', className = '' }) {
  const ref = useRef(null)
  useLayoutEffect(() => {
    ref.current.textContent = text ?? ''
    renderMathInElement(ref.current, { delimiters: DELIMITERS, throwOnError: false, trust: false, strict: 'ignore' })
  }, [text])
  return <Element ref={ref} className={'math-text ' + className} />
}

function Formula({ text }) {
  const ref = useRef(null)
  useLayoutEffect(() => {
    const element = ref.current
    element.replaceChildren()
    if (/[$]|\\[[(]/.test(text)) {
      element.textContent = text
      renderMathInElement(element, { delimiters: DELIMITERS, throwOnError: false, trust: false, strict: 'ignore' })
      return
    }
    for (const part of text.split(/([；;])/)) {
      const expression = part.trim()
      if (!expression || /[；;]/.test(expression) || /\p{Script=Han}/u.test(expression)) {
        element.append(part)
        continue
      }
      const tex = expression
        .replace(/\^\(([^()]*)\)/g, '^{$1}')
        .replace(/_([a-zA-Z]{2,})/g, '_{\\mathrm{$1}}')
        .replace(/[²³]/g, (char) => char === '²' ? '^{2}' : '^{3}')
        .replaceAll('·', '\\cdot ').replaceAll('×', '\\times ').replaceAll('°', '^{\\circ}')
      const span = document.createElement('span')
      try {
        katex.render(tex, span, { throwOnError: true, trust: false, strict: 'ignore' })
      } catch {
        span.textContent = expression
      }
      element.append(span)
    }
  }, [text])
  return <div className="formula" ref={ref} />
}

function Header({ active, onChange, catalogOpen, onToggleCatalog }) {
  return (
    <header className="topbar">
      <div className="topbar-inner">
        <div className="brand">
          <span className="brand-mark"><NotebookPen size={23} strokeWidth={1.8} aria-hidden="true" /></span>
          <span>理科练习室<small>人教版 · 八年级</small></span>
        </div>
        <nav className="subject-tabs" aria-label="切换学科">
          {SUBJECTS.map(({ id, icon: Icon, label }) => (
            <button key={id} type="button" aria-pressed={id === active} onClick={() => onChange(id)}>
              <Icon size={17} strokeWidth={1.9} aria-hidden="true" />{label}
            </button>
          ))}
        </nav>
        <button type="button" className="catalog-toggle button-subtle"
          aria-expanded={catalogOpen} aria-controls="catalog" onClick={onToggleCatalog}>
          {catalogOpen ? <X size={17} /> : <Menu size={17} />} 目录
        </button>
      </div>
    </header>
  )
}

function Catalog({ subject, book, currentChapter, currentSection, onVolume, onSection, mobileOpen }) {
  const [expanded, setExpanded] = useState({})
  return (
    <aside id="catalog" className={'catalog ' + (mobileOpen ? 'catalog-open' : '')}>
      <nav aria-label="教材目录">
        <div className="catalog-heading"><BookOpen size={19} aria-hidden="true" /><h2>教材目录</h2></div>
        <div className="volume-switch" aria-label="教材册别">
          {subject.books.map((item) => (
            <button type="button" key={item.id} aria-pressed={book.id === item.id} onClick={() => onVolume(item.volume)}>
              {item.volume === '8a' ? '上册' : '下册'}
            </button>
          ))}
        </div>
        <ul className="chapter-list">
          {book.chapters.map((chapter) => {
            const open = expanded[chapter.id] ?? chapter.id === currentChapter?.id
            return (
              <li key={chapter.id}>
                <button type="button" className="chapter-button" aria-expanded={open}
                  aria-controls={'sections-' + chapter.id}
                  onClick={() => setExpanded({ ...expanded, [chapter.id]: !open })}>
                  <span>{chapter.name}</span>
                  {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                </button>
                <ul className="section-list" id={'sections-' + chapter.id} hidden={!open}>
                  {chapter.sections.map((section) => (
                    <li key={section.id}>
                      <button type="button" className="section-link" data-section={section.id}
                        aria-current={section.id === currentSection?.id ? 'page' : undefined}
                        onClick={() => onSection(section.id)}>
                        <span>{section.name}</span><small aria-label={section.question_count + ' 道题'}>{section.question_count}</small>
                      </button>
                    </li>
                  ))}
                </ul>
              </li>
            )
          })}
        </ul>
      </nav>
    </aside>
  )
}

function StudyPanel({ concepts, experiments }) {
  return (
    <details className="study-panel">
      <summary>
        <span className="study-icon"><BookOpen size={22} aria-hidden="true" /></span>
        <span className="study-label"><strong>知识点与实验速览</strong>
          <small>{concepts.length} 个知识点{experiments.length > 0 ? ' · ' + experiments.length + ' 个实验' : ''}</small>
        </span>
        <ChevronDown className="study-chevron" size={20} aria-hidden="true" />
      </summary>
      <div className="study-content" tabIndex={0} role="region" aria-label="知识点与实验卡片">
        {concepts.length > 0 && (
          <>
            <h3>知识点</h3>
            <div className="study-grid">
              {concepts.map((item) => (
                <article className="study-card" key={item.id}>
                  <MathText as="h4" text={item.name} />
                  {item.definition && <MathText as="p" text={item.definition} />}
                  {item.formula && <Formula text={item.formula} />}
                  {item.examples.length > 0 && (
                    <p className="example"><strong>例如</strong> <MathText text={item.examples.join('；')} /></p>
                  )}
                </article>
              ))}
            </div>
          </>
        )}
        {experiments.length > 0 && (
          <>
            <h3 className="flex items-center gap-2"><FlaskConical size={17} /> 实验</h3>
            <div className="study-grid">
              {experiments.map((item) => (
                <article className="study-card" key={item.id}>
                  <MathText as="h4" text={item.name} />
                  <dl className="experiment-notes">
                    {[
                      ['器材', item.equipment.join('；')], ['步骤', item.steps.join('\n')],
                      ['现象', item.phenomena], ['结论', item.conclusion],
                    ].filter(([, text]) => text).map(([label, text]) => (
                      <div key={label}><dt>{label}</dt><dd><MathText text={text} /></dd></div>
                    ))}
                  </dl>
                </article>
              ))}
            </div>
          </>
        )}
        {concepts.length === 0 && experiments.length === 0 && <p>本节暂无速览卡片。</p>}
      </div>
    </details>
  )
}

function Diagnosis({ concepts }) {
  return (
    <section className="diagnosis" aria-labelledby="diagnosis-title">
      <div className="diagnosis-heading">
        <span className="diagnosis-icon"><GitBranch size={20} aria-hidden="true" /></span>
        <h3 id="diagnosis-title">错题溯源 <small>前置先修知识点</small></h3>
      </div>
      {concepts.length === 0 ? <p className="diagnosis-empty">图谱暂未记录这道题的前置知识点。</p> : (
        <div className="diagnosis-list">
          {concepts.map((item) => {
            const origins = item.locations?.filter((place) => item.id.startsWith(place.book_id + '_')) ?? []
            const locations = origins.length ? origins : (item.locations || []).slice(0, 1)
            return (
              <article key={item.id} className="diagnosis-card">
                <div className="flex items-start justify-between gap-3">
                  <MathText as="h4" text={item.name} />
                  <span className="hop">{item.hop === 1 ? '直接前置' : '两跳前置'}</span>
                </div>
                {item.definition && <MathText as="p" text={item.definition} />}
                {locations.length > 0 && (
                  <ul className="origins" aria-label="来源章节">
                    {locations.map((place) => (
                      <li key={place.section_id}><BookOpen size={14} aria-hidden="true" />
                        <span>{[place.book_name, place.chapter_name, place.section_name].filter(Boolean).join(' › ')}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}

function Feedback({ result, question }) {
  const answers = Array.isArray(result.correct_answer)
    ? result.correct_answer.map((key) => key + ' · ' + question.options[key]).join('；')
    : result.correct_answer
  return (
    <div className="feedback" id="answer-feedback">
      <div className={'verdict ' + (result.correct ? 'verdict-correct' : 'verdict-wrong')} role="status">
        {result.correct ? <Check size={20} /> : <CircleAlert size={20} />}
        <div><strong>{result.correct ? '回答正确' : '回答有误'}</strong>
          <div><span>标准答案</span> <MathText text={answers} /></div>
        </div>
      </div>
      <section className="evidence" aria-labelledby="evidence-title">
        <h3 id="evidence-title"><BookOpen size={16} /> 教材依据与解析</h3>
        {result.evidence.map((item, index) => (
          <blockquote key={index}>
            <small>{item.kind === 'concept_definition' ? '图谱概念定义' : '图谱收录的教材依据'}</small>
            <MathText as="p" text={item.text} />
          </blockquote>
        ))}
        {result.explanation && <MathText as="p" text={result.explanation} />}
        {!result.evidence.length && !result.explanation && <p>图谱暂未提供这道题的教材依据。</p>}
      </section>
    </div>
  )
}

function Practice({ questions, attempts, onResult }) {
  const [index, setIndex] = useState(() => Math.max(0, questions.findIndex((q) => !attempts[q.id])))
  const [selected, setSelected] = useState([])
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const inFlight = useRef(null)
  const heading = useRef(null)

  useEffect(() => () => inFlight.current?.abort(), [])
  if (!questions.length) return <section className="empty-card">本节暂无练习题。</section>

  const question = questions[index]
  const attempt = attempts[question.id]
  const result = attempt?.result
  const textMode = question.type === 'free_response'
  const multi = question.type === 'multiple_choice'
  const chosen = attempt?.selected ?? selected
  const ready = textMode ? Boolean(draft.trim()) : selected.length > 0

  function move(offset) {
    setIndex((current) => current + offset)
    setSelected([])
    setDraft('')
    setError('')
    requestAnimationFrame(() => heading.current?.focus())
  }

  async function submit(event) {
    event.preventDefault()
    if (!ready || result || inFlight.current) return
    const controller = new AbortController()
    inFlight.current = controller
    setSending(true)
    setError('')
    try {
      const response = await api('/submit', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
        body: JSON.stringify({
          question_id: question.id,
          ...(textMode ? { response_text: draft } : { selected_options: selected }),
        }),
      })
      if (!controller.signal.aborted) onResult(question.id, { result: response, selected, draft })
    } catch (failure) {
      if (!controller.signal.aborted) setError('提交失败。' + failure.message)
    } finally {
      inFlight.current = null
      if (!controller.signal.aborted) setSending(false)
    }
  }

  return (
    <>
      <section className="practice" aria-labelledby="practice-title">
        <div className="practice-top">
          <h2 id="practice-title"><ListChecks size={20} aria-hidden="true" /> 随堂练习</h2>
          <div className="question-pagination tabular-nums" aria-label="题目导航">
            <button className="button-icon" type="button" aria-label="上一题" disabled={index === 0 || sending} onClick={() => move(-1)}>
              <ChevronLeft size={17} />
            </button>
            <span><strong>{index + 1}</strong> / {questions.length}</span>
            <button className="button-icon" type="button" aria-label="下一题" disabled={index + 1 === questions.length || sending} onClick={() => move(1)}>
              <ChevronRight size={17} />
            </button>
          </div>
        </div>
        <form className="practice-body" onSubmit={submit}>
          <div className="question-meta"><span className="question-type">{TYPES[question.type]}</span>
            <span>{question.source === 'exercise' ? '教材练习' : 'K12-Bench'}</span>
          </div>
          <h3 className="question-stem" ref={heading} tabIndex={-1}><MathText text={question.prompt} /></h3>
          {textMode ? (
            <textarea aria-label="作答内容" placeholder="在这里输入你的答案" rows={4} maxLength={4000}
              disabled={sending || Boolean(result)} value={attempt?.draft ?? draft} onChange={(event) => setDraft(event.target.value)} />
          ) : (
            <fieldset className="option-list" disabled={sending || Boolean(result)}>
              <legend className="sr-only">{multi ? '请选择所有正确选项' : '请选择一个选项'}</legend>
              {Object.entries(question.options).map(([key, text]) => {
                const checked = chosen.includes(key)
                const answer = result?.correct_answer.includes(key)
                const tone = result ? (answer ? 'option-correct' : checked ? 'option-wrong' : '') : checked ? 'option-selected' : ''
                return (
                  <label key={key} className={'option ' + tone}>
                    <input className="sr-only" type={multi ? 'checkbox' : 'radio'} name="answer" value={key} checked={checked}
                      onChange={() => setSelected((current) => !multi ? [key] : checked ? current.filter((item) => item !== key) : [...current, key])} />
                    <span className={'option-key ' + (multi ? 'option-checkbox' : '')} aria-hidden="true">{multi && checked ? <Check size={15} /> : key}</span>
                    <MathText text={text} as="span" className="option-text" />
                    {answer && <Check className="option-mark" size={17} aria-label="正确选项" />}
                    {result && checked && !answer && <X className="option-mark" size={17} aria-label="所选错误选项" />}
                  </label>
                )
              })}
            </fieldset>
          )}
          {error && <p className="inline-error" role="alert">{error}</p>}
          {result && <Feedback result={result} question={question} />}
          <div className="practice-actions">
            <p>{result ? '已作答' : multi ? '可选择多项' : textMode ? '作答后可查看参考答案' : '请选择一个选项'}</p>
            {result ? (
              index + 1 < questions.length && (
                <button type="button" className="button-primary" onClick={() => move(1)}>继续下一题 <ArrowRight size={16} /></button>
              )
            ) : <button type="submit" className="button-primary" disabled={!ready || sending}>
              {sending ? '提交中…' : '提交答案'} <ArrowRight size={16} />
            </button>}
          </div>
        </form>
      </section>
      {result && !result.correct && <Diagnosis concepts={result.prerequisite_diagnosis || []} />}
    </>
  )
}

function Loading({ label }) {
  return <section className="empty-card" role="status"><span className="spinner" aria-hidden="true" />{label}</section>
}

function LoadError({ message, retry }) {
  return (
    <section className="empty-card" role="alert">
      <CircleAlert size={20} /><p>{message}</p>
      <button type="button" className="button-subtle" onClick={retry}>重新加载</button>
    </section>
  )
}

function App() {
  const [subjectId, setSubjectId] = useState('math')
  const [volumeBySubject, setVolumeBySubject] = useState({})
  const [sectionByBook, setSectionByBook] = useState({})
  const [catalogOpen, setCatalogOpen] = useState(false)
  const [progress, setProgress] = useState({})
  const catalog = useResource('catalog', loadCatalog)
  const subject = catalog.data?.subjects.find((item) => item.id === subjectId)
  const book = subject?.books.find((item) => item.volume === (volumeBySubject[subjectId] || '8a'))
  const sections = book?.chapters.flatMap((item) => item.sections) ?? []
  const section = sections.find((item) => item.id === sectionByBook[book.id])
    || sections.find((item) => item.question_count > 0) || sections[0]
  const chapter = book?.chapters.find((item) => item.sections.some((entry) => entry.id === section?.id))
  const lesson = useResource(section?.id, loadLesson)
  const attempts = progress[section?.id] || {}
  const completed = Object.keys(attempts).length
  const total = lesson.data?.questions.length ?? section?.question_count ?? 0

  function changeSubject(id) {
    setSubjectId(id)
    setCatalogOpen(false)
    window.scrollTo(0, 0)
  }

  function changeSection(id) {
    setSectionByBook((value) => ({ ...value, [book.id]: id }))
    setCatalogOpen(false)
    window.scrollTo(0, 0)
  }

  function recordAnswer(id, attempt) {
    setProgress((value) => ({ ...value, [section.id]: { ...value[section.id], [id]: attempt } }))
  }

  return (
    <>
      <a className="skip-link" href="#main-content">跳到练习</a>
      <Header active={subjectId} onChange={changeSubject} catalogOpen={catalogOpen} onToggleCatalog={() => setCatalogOpen(!catalogOpen)} />
      <div className="workspace">
        {book && <Catalog subject={subject} book={book} currentChapter={chapter} currentSection={section}
          mobileOpen={catalogOpen} onVolume={(value) => setVolumeBySubject({ ...volumeBySubject, [subjectId]: value })}
          onSection={changeSection} />}
        <main id="main-content" className="main-content" tabIndex={-1}>
          {catalog.error && <LoadError message={catalog.error} retry={catalog.retry} />}
          {!catalog.data && !catalog.error && <Loading label="正在加载教材目录…" />}
          {catalog.data && !section && <section className="empty-card">本册暂无小节。</section>}
          {section && (
            <>
              <div className="lesson-header">
                <div>
                  <div className="breadcrumb"><span>{book.name}</span><ChevronRight size={14} aria-hidden="true" /><span>{chapter.name}</span></div>
                  <h1>{section.name}</h1>
                </div>
                {total > 0 && <div className="progress-block">
                  <div><label htmlFor="section-progress">本节进度</label><span className="tabular-nums"><strong>{completed}</strong> / {total}</span></div>
                  <progress id="section-progress" value={completed} max={total} />
                </div>}
              </div>
              {lesson.error && <LoadError message={lesson.error} retry={lesson.retry} />}
              {!lesson.data && !lesson.error && <Loading label="正在加载预习和练习…" />}
              {lesson.data && (
                <div className="lesson-stack" key={section.id}>
                  <StudyPanel concepts={lesson.data.concepts} experiments={lesson.data.experiments} />
                  <Practice questions={lesson.data.questions} attempts={attempts} onResult={recordAnswer} />
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </>
  )
}

createRoot(document.getElementById('root')).render(<App />)
