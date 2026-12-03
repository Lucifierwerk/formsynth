import React, { useEffect, useState } from 'react'
import { Play, Pause, Square, Loader2, Zap, Download, Upload } from 'lucide-react'
import { useStore } from '../store'
import { api, ApiError, openJobWS } from '../api'
import type { JobConfig, WSMessage } from '../types'
import clsx from 'clsx'

export function Toolbar() {
  const {
    url, setUrl, form, setForm, setQuestions,
    questions, jobSettings,
    activeJob, setActiveJob, updateJobStatus,
    clearLogs, appendLog, setLogs, setJobSettings,
    parsing, setParsing,
  } = useStore()

  const isRunning = activeJob?.status === 'running'
  const isPaused  = activeJob?.status === 'paused'
  const canControl = isRunning || isPaused
  const jobId = activeJob?.id
  const [testMode, setTestMode] = useState(false)
  const [starting, setStarting] = useState(false)

  useEffect(() => {
    api.getMode().then(result => setTestMode(result.test_mode)).catch(() => {})
  }, [])

  useEffect(() => {
    if (!jobId) return
    const id = jobId
    let disposed = false
    let connection: WebSocket
    let retry: ReturnType<typeof setTimeout>

    async function refreshAndReconnect() {
      try {
        const job = await api.getJob(id)
        if (!disposed && useStore.getState().activeJob?.id === id) updateJobStatus(job)
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) {
          if (!disposed && useStore.getState().activeJob?.id === id) setActiveJob(null)
          return
        }
      }
      if (!disposed) connect()
    }

    function connect() {
      connection = openJobWS(id)
      connection.onmessage = (event) => {
        if (disposed || useStore.getState().activeJob?.id !== id) return
        const msg: WSMessage = JSON.parse(event.data)
        if (msg.type === 'snapshot') {
          setLogs(msg.logs)
          updateJobStatus(msg.status)
        } else if (msg.type === 'log') {
          appendLog(msg)
        } else {
          const { type: _, ...status } = msg
          updateJobStatus(status)
        }
      }
      connection.onclose = () => {
        if (!disposed) retry = setTimeout(refreshAndReconnect, 1000)
      }
    }

    connect()
    return () => {
      disposed = true
      clearTimeout(retry)
      connection.close()
    }
  }, [jobId, appendLog, setActiveJob, setLogs, updateJobStatus])

  async function handleParse() {
    const parsedUrl = url.trim()
    if (!parsedUrl) return
    setParsing(true)
    try {
      const res = await api.parseForm(parsedUrl)
      if (useStore.getState().url.trim() !== parsedUrl) return
      if (res.success && res.form) {
        setForm(res.form)
      } else {
        alert('Ошибка парсинга: ' + (res.error ?? 'Неизвестная ошибка'))
      }
    } catch (e: any) {
      if (useStore.getState().url.trim() === parsedUrl) alert('Ошибка сети: ' + e.message)
    } finally {
      setParsing(false)
    }
  }

  async function handleStart() {
    if (!form) return alert('Сначала спарсите форму')
    if (!testMode && form.provider === 'yandex' && form.can_submit === false) {
      return alert('Конфигурация сохранена для локальной генерации. Разберите публичную ссылку заново для онлайн-отправки.')
    }
    setStarting(true)
    clearLogs()
    const config: JobConfig = {
      url,
      form_id: form.form_id,
      questions,
      page_transitions: form.page_transitions ?? {},
      ...jobSettings,
    }
    try {
      const res = await api.startJob(config)
      setActiveJob(res.job)
    } catch (e: any) {
      alert('Ошибка запуска: ' + e.message)
    } finally {
      setStarting(false)
    }
  }

  async function handlePause() {
    if (!activeJob) return
    try {
      if (isPaused) await api.resumeJob(activeJob.id)
      else await api.pauseJob(activeJob.id)
    } catch (e: any) {
      alert(e.message)
    }
  }

  async function handleStop() {
    if (!activeJob) return
    try {
      await api.stopJob(activeJob.id)
    } catch (e: any) {
      alert(e.message)
    }
  }

  function handleExport() {
    const cfg = { url, form, questions, settings: jobSettings }
    const blob = new Blob([JSON.stringify(cfg, null, 2)], { type: 'application/json' })
    const a = document.createElement('a')
    const objectUrl = URL.createObjectURL(blob)
    a.href = objectUrl
    a.download = `formsynth-config-${Date.now()}.json`
    a.click()
    setTimeout(() => URL.revokeObjectURL(objectUrl), 0)
  }

  function handleImport(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    const reader = new FileReader()
    reader.onload = (ev) => {
      try {
        const cfg = JSON.parse(ev.target?.result as string)
        if (typeof cfg.url === 'string') setUrl(cfg.url)
        if ('form' in cfg) setForm(cfg.form)
        if (cfg.questions) setQuestions(cfg.questions)
        const settings = Object.entries(cfg.settings ?? {}).filter(([key, value]) =>
          Object.prototype.hasOwnProperty.call(jobSettings, key) && typeof value === 'number' && Number.isFinite(value)
        )
        setJobSettings(Object.fromEntries(settings))
      } catch { alert('Неверный формат файла конфигурации') }
    }
    reader.readAsText(file)
    e.target.value = ''
  }

  return (
    <header className="border-b border-border bg-surface/80 backdrop-blur sticky top-0 z-20">
      <div className="max-w-[1600px] mx-auto px-4 py-3 flex items-center gap-3 flex-wrap">
        <div className="flex items-center gap-2 mr-2 shrink-0">
          <Zap size={18} className="text-accent" />
          <span className="font-mono text-sm font-medium text-text">FormSynth</span>
          {testMode && <span className="text-xs text-accent">Тестовый режим</span>}
        </div>

        <input
          className="input flex-1 min-w-[260px] font-mono text-xs"
          placeholder={testMode ? 'demo или demo-yandex' : 'Ссылка на Google Forms или Яндекс Формы'}
          value={url}
          onChange={e => setUrl(e.target.value)}
          onKeyDown={e => e.key === 'Enter' && handleParse()}
        />

        <button className="btn-primary flex items-center gap-2 shrink-0" onClick={handleParse} disabled={parsing || !url}>
          {parsing ? <Loader2 size={14} className="animate-spin" /> : null}
          {parsing ? 'Парсинг…' : 'Парсить'}
        </button>

        <div className="h-6 w-px bg-border mx-1" />

        <button
          className="btn-primary flex items-center gap-2 shrink-0"
          onClick={handleStart}
          disabled={!form || canControl || starting}
        >
          <Play size={14} />
          {form?.provider === 'yandex' && !testMode ? 'Отправить' : 'Старт'}
        </button>

        <button
          className={clsx('btn flex items-center gap-2 shrink-0', isPaused
            ? 'bg-accent/20 text-accent border border-accent/30 hover:bg-accent/30'
            : 'btn-ghost')}
          onClick={handlePause}
          disabled={!canControl}
        >
          <Pause size={14} />
          {isPaused ? 'Продолжить' : 'Пауза'}
        </button>

        <button className="btn-danger flex items-center gap-2 shrink-0" onClick={handleStop} disabled={!canControl}>
          <Square size={14} />
          Стоп
        </button>

        <div className="h-6 w-px bg-border mx-1" />

        <button className="btn-ghost flex items-center gap-2 shrink-0" title="Экспорт конфига" onClick={handleExport}>
          <Download size={14} />
        </button>

        <label className="btn-ghost flex items-center gap-2 shrink-0 cursor-pointer" title="Импорт конфига">
          <Upload size={14} />
          <input type="file" accept=".json" className="hidden" onChange={handleImport} />
        </label>
      </div>
    </header>
  )
}
