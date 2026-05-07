import { useState, useRef, useEffect } from 'react'

const API = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || 'http://localhost:8001'

type Step = 'idle' | 'tts' | 'lipsync' | 'done' | 'error'

interface PresetImage {
  name: string
  file: string
  url: string
}

export default function App() {
  const [text, setText] = useState('')
  const [step, setStep] = useState<Step>('idle')
  const [error, setError] = useState('')
  const [videoUrl, setVideoUrl] = useState('')
  const [audioUrl, setAudioUrl] = useState('')
  const [presets, setPresets] = useState<PresetImage[]>([])
  const [selectedPreset, setSelectedPreset] = useState<PresetImage | null>(null)
  const [uploadedImage, setUploadedImage] = useState<{ file: string; url: string } | null>(null)
  const [refAudioFile, setRefAudioFile] = useState<string | null>(null)
  const [refAudioUrl, setRefAudioUrl] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const refAudioRef = useRef<HTMLInputElement>(null)
  const videoRef = useRef<HTMLVideoElement>(null)

  useEffect(() => {
    fetch(`${API}/presets`)
      .then(r => r.json())
      .then(data => {
        const imgs: PresetImage[] = (data.images || []).slice(0, 4).map((img: PresetImage) => ({
          ...img,
          url: `${API}${img.url}`,
        }))
        setPresets(imgs)
        if (imgs.length > 0) setSelectedPreset(imgs[0])
      })
      .catch(() => {
        setError('無法載入預設圖片，請手動上傳圖片')
        setStep('error')
      })
  }, [])

  const activeImage = uploadedImage ?? selectedPreset

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    const form = new FormData()
    form.append('file', file)
    try {
      const res = await fetch(`${API}/upload`, { method: 'POST', body: form })
      const data = await res.json()
      if (data.file) {
        setUploadedImage({ file: data.file, url: `${API}${data.url}` })
        setSelectedPreset(null)
      }
    } catch {
      setError('圖片上傳失敗')
    }
    e.target.value = ''
  }

  const handleRefAudioUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    const form = new FormData()
    form.append('file', file)
    try {
      const res = await fetch(`${API}/upload_audio`, { method: 'POST', body: form })
      const data = await res.json()
      if (data.file) {
        setRefAudioFile(data.file)
        setRefAudioUrl(`${API}${data.url}`)
      }
    } catch {
      setError('音頻上傳失敗')
    }
    e.target.value = ''
  }

  const generate = async () => {
    if (isGenerating) return
    if (!text.trim()) {
      setError('請輸入要合成的文字')
      setStep('error')
      return
    }
    if (!activeImage) {
      setError('請選擇人物圖片（圖片載入中，請稍候再試）')
      setStep('error')
      return
    }
    setStep('tts')
    setError('')
    setVideoUrl('')
    setAudioUrl('')

    try {
      // Step 1: TTS
      const ttsRes = await fetch(`${API}/tts`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: text.trim(), ...(refAudioFile ? { reference: refAudioFile } : {}) }),
      })
      if (!ttsRes.ok) {
        const err = await ttsRes.json()
        throw new Error(err.detail || 'TTS 失敗')
      }
      const ttsData = await ttsRes.json()
      setAudioUrl(`${API}${ttsData.url}`)

      // Step 2: Lipsync — submit job (returns immediately)
      setStep('lipsync')
      const lipRes = await fetch(`${API}/lipsync`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ audio: ttsData.file, image: activeImage.file }),
      })
      if (!lipRes.ok) {
        const err = await lipRes.json()
        throw new Error(err.detail || 'Lipsync 提交失敗')
      }
      const { job_id } = await lipRes.json()

      // Poll status every 3s, retry up to 5 consecutive network errors before giving up
      const lipData = await (async () => {
        let failStreak = 0
        for (let i = 0; i < 120; i++) {
          await new Promise(r => setTimeout(r, 3000))
          try {
            const st = await fetch(`${API}/lipsync/${job_id}`)
            if (!st.ok) throw new Error(`狀態查詢失敗 HTTP ${st.status}`)
            const data = await st.json()
            failStreak = 0
            if (data.status === 'done') return data
            if (data.status === 'error') throw new Error(data.error || 'Lipsync 失敗')
          } catch (fetchErr) {
            failStreak++
            if (failStreak >= 5) throw new Error(`網路連線中斷 (${failStreak} 次): ${fetchErr instanceof Error ? fetchErr.message : fetchErr}`)
          }
        }
        throw new Error('Lipsync timeout (超過 6 分鐘)')
      })()

      setVideoUrl(`${API}${lipData.url}`)
      setStep('done')

      // Scroll to video
      setTimeout(() => videoRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 100)
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : '未知錯誤')
      setStep('error')
    }
  }

  const isGenerating = step === 'tts' || step === 'lipsync'

  return (
    <div className="page">
      <header className="header">
        <div className="logo">🎬</div>
        <h1>VideoEngine</h1>
        <p className="subtitle">AI 語音影片合成</p>
      </header>

      <main className="main">
        {/* Video result */}
        {videoUrl && (
          <section className="video-section" ref={videoRef as React.RefObject<HTMLElement>}>
            <video
              key={videoUrl}
              src={videoUrl}
              controls
              autoPlay
              playsInline
              className="video-player"
            />
            <div className="video-actions">
              <a href={videoUrl} download className="btn btn-outline">⬇ 下載影片</a>
              {audioUrl && <a href={audioUrl} download className="btn btn-outline">⬇ 下載音頻</a>}
            </div>
          </section>
        )}

        {/* Control card */}
        <section className="card">
          {/* Text input */}
          <div className="field">
            <label className="field-label">輸入文字</label>
            <textarea
              value={text}
              onChange={e => setText(e.target.value)}
              placeholder="輸入要合成的文字，例如：你好，很高興認識你。"
              rows={3}
              disabled={isGenerating}
              onKeyDown={e => {
                if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) generate()
              }}
            />
            <span className="field-hint">Ctrl+Enter 快速生成</span>
          </div>

          {/* Image picker */}
          <div className="field">
            <label className="field-label">選擇人物圖片</label>
            <div className="image-grid">
              {presets.map(p => (
                <button
                  key={p.file}
                  className={`img-card ${!uploadedImage && selectedPreset?.file === p.file ? 'selected' : ''}`}
                  onClick={() => { setSelectedPreset(p); setUploadedImage(null) }}
                  disabled={isGenerating}
                  title={p.name}
                >
                  <img src={p.url} alt={p.name} loading="lazy" />
                  <span>{p.name}</span>
                </button>
              ))}
              <button
                className={`img-card upload-card ${uploadedImage ? 'selected' : ''}`}
                onClick={() => fileRef.current?.click()}
                disabled={isGenerating}
              >
                {uploadedImage
                  ? <img src={uploadedImage.url} alt="已上傳" />
                  : <span className="upload-icon">＋</span>}
                <span>上傳圖片</span>
              </button>
            </div>
            <input ref={fileRef} type="file" accept="image/*" onChange={handleUpload} hidden />
          </div>

          {/* Reference audio upload */}
          <div className="field">
            <label className="field-label">參考音色（選填）</label>
            <div className="ref-audio-row">
              <button
                className={`btn btn-outline${refAudioFile ? ' ref-audio-active' : ''}`}
                onClick={() => refAudioRef.current?.click()}
                disabled={isGenerating}
              >
                {refAudioFile ? '✓ 已上傳音色' : '＋ 上傳參考音頻'}
              </button>
              {refAudioFile && (
                <button
                  className="btn btn-outline"
                  onClick={() => { setRefAudioFile(null); setRefAudioUrl(null) }}
                  disabled={isGenerating}
                  title="移除"
                >
                  ✕
                </button>
              )}
            </div>
            {refAudioUrl && <audio src={refAudioUrl} controls className="audio-player" />}
            <span className="field-hint">
              {refAudioFile ? '語音將複製此音色' : '上傳 3-10 秒聲音樣本，複製任何人的聲音。不上傳則使用預設音色'}
            </span>
            <input ref={refAudioRef} type="file" accept="audio/*" onChange={handleRefAudioUpload} hidden />
          </div>

          {/* Progress steps */}
          <div className="progress">
            <StepItem
              num="1"
              label="TTS 語音合成"
              active={step === 'tts'}
              done={step === 'lipsync' || step === 'done'}
            />
            <div className="progress-line" />
            <StepItem
              num="2"
              label="Lipsync 影片合成"
              active={step === 'lipsync'}
              done={step === 'done'}
            />
          </div>

          {/* Audio preview (shown during/after lipsync) */}
          {audioUrl && (
            <div className="field">
              <label className="field-label">語音預覽</label>
              <audio src={audioUrl} controls className="audio-player" />
            </div>
          )}

          {/* Error message */}
          {step === 'error' && error && (
            <div className="error-box">
              <strong>錯誤：</strong>
              <pre>{error}</pre>
            </div>
          )}

          {/* Generate button */}
          <button
            className="btn btn-primary"
            onClick={generate}
            disabled={isGenerating}
          >
            {step === 'tts'
              ? '⟳ 生成語音中…'
              : step === 'lipsync'
              ? '⟳ 合成影片中…'
              : '▶ 生成影片'}
          </button>
        </section>
      </main>
    </div>
  )
}

function StepItem({
  num, label, active, done,
}: {
  num: string; label: string; active: boolean; done: boolean
}) {
  return (
    <div className={`step-item ${active ? 'active' : ''} ${done ? 'done' : ''}`}>
      <div className="step-dot">
        {done ? '✓' : active ? <span className="spinner" /> : num}
      </div>
      <span className="step-label">{label}</span>
    </div>
  )
}
