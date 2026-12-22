import { useState } from 'react'

const TABS = ['Voice', 'Models', 'Permissions', 'API keys', 'General']
const SERVICES = [
  ['NVIDIA_API_KEY', 'NVIDIA NIM', 'https://build.nvidia.com'],
  ['GROQ_API_KEY', 'Groq', 'https://console.groq.com'],
  ['OPENROUTER_API_KEY', 'OpenRouter', 'https://openrouter.ai'],
  ['HF_TOKEN', 'Hugging Face (optional)', 'https://huggingface.co/settings/tokens'],
  ['BRAVE_API_KEY', 'Brave Search (optional)', 'https://brave.com/search/api'],
  ['OPENWEATHER_API_KEY', 'OpenWeatherMap (optional)', 'https://openweathermap.org/api'],
  ['PICOVOICE_ACCESS_KEY', 'Picovoice (optional, not open source)', 'https://console.picovoice.ai'],
]

export default function Settings({ settings, keyResult, send, onClose }) {
  const [tab, setTab] = useState('Voice')
  const [draft, setDraft] = useState(() => structuredClone(settings.config))
  const [keys, setKeys] = useState({})
  const [saved, setSaved] = useState(false)
  const [google, setGoogle] = useState({ client_id: '', client_secret: '' })
  const [waiting, setWaiting] = useState(null) // the result shown before this sign-in attempt

  const set = (section, name, value) => {
    setSaved(false)
    setDraft((d) => (name === null ? { ...d, [section]: value } : { ...d, [section]: { ...d[section], [name]: value } }))
  }
  const field = (label, section, name, type = 'text', extra = {}) => (
    <label className="field">
      <span>{label}</span>
      {type === 'checkbox' ? (
        <input type="checkbox" checked={draft[section][name]} onChange={(e) => set(section, name, e.target.checked)} />
      ) : (
        <input type={type} value={draft[section][name]} {...extra}
          onChange={(e) => set(section, name, type === 'number' ? Number(e.target.value) : e.target.value)} />
      )}
    </label>
  )
  const save = () => {
    send('set_settings', draft)
    setSaved(true)
  }
  const auto = new Set(draft.permissions.auto_modify)

  return (
    <div className="modal-back" onKeyDown={(e) => e.key === 'Escape' && onClose()}>
      <div className="modal settings" role="dialog" aria-modal="true" aria-label="Settings">
        <header>
          <h2>Settings</h2>
          <button onClick={onClose} autoFocus>Close</button>
        </header>
        <nav>
          {TABS.map((t) => <button key={t} className={t === tab ? 'on' : ''} onClick={() => setTab(t)}>{t}</button>)}
        </nav>
        <div className="body">
          {tab === 'Voice' && <>
            {field('Voice enabled', 'voice', 'enabled', 'checkbox')}
            {field('Speak replies', 'voice', 'speak_replies', 'checkbox')}
            {field('Wake word', 'voice', 'wake_word')}
            <label className="field"><span>Wake engine</span>
              <select value={draft.voice.wake_engine} onChange={(e) => set('voice', 'wake_engine', e.target.value)}>
                <option value="openwakeword">openWakeWord (free)</option>
                <option value="porcupine">Porcupine (needs Picovoice key)</option>
              </select></label>
            {field('Wake threshold (0-1)', 'voice', 'wake_threshold', 'number', { min: 0.1, max: 0.95, step: 0.05 })}
            <label className="field"><span>Voice</span>
              <select value={draft.voice.tts_voice} onChange={(e) => set('voice', 'tts_voice', e.target.value)}>
                {settings.voices.map((v) => <option key={v}>{v}</option>)}
              </select></label>
            {field('Speech recognition model', 'voice', 'stt_model')}
            {field('Barge-in (interrupt by speaking)', 'voice', 'barge_in', 'checkbox')}
            {field('Barge-in loudness ratio', 'voice', 'barge_in_ratio', 'number', { min: 1.2, max: 8, step: 0.1 })}
            {field('Push-to-talk hotkey', 'voice', 'ptt_hotkey')}
            <p className="hint">Engine, recognition model, hotkey and enabling voice take effect after a restart.</p>
          </>}
          {tab === 'Models' && <>
            {['quick', 'plan', 'vision'].map((task) => (
              <fieldset key={task}>
                <legend>{task === 'quick' ? 'Quick commands' : task === 'plan' ? 'Planning and reasoning' : 'Vision'}</legend>
                <label className="field"><span>Try in this order</span>
                  <input value={draft.routes[task].join(', ')}
                    onChange={(e) => set('routes', task, e.target.value.split(',').map((s) => s.trim()).filter(Boolean))} /></label>
                {Object.keys(draft.models[task]).map((p) => (
                  <label className="field" key={p}>
                    <span>{p} {settings.providers[p] ? '' : '(not set up)'}</span>
                    <input value={draft.models[task][p]}
                      onChange={(e) => set('models', task, { ...draft.models[task], [p]: e.target.value })} />
                  </label>
                ))}
              </fieldset>
            ))}
          </>}
          {tab === 'Permissions' && <>
            <p className="hint">Reading is automatic. Destructive actions (delete, registry, network, system folders,
              PowerShell, sending mail) always ask and cannot be changed here. Tick the changes that may run without asking.</p>
            {field('Seconds to answer before refusing', 'permissions', 'confirm_timeout', 'number', { min: 10, max: 300 })}
            <div className="checks">
              {settings.modify_actions.map((name) => (
                <label key={name}>
                  <input type="checkbox" checked={auto.has(name)} onChange={(e) => {
                    const next = new Set(auto)
                    if (e.target.checked) next.add(name)
                    else next.delete(name)
                    set('permissions', 'auto_modify', [...next])
                  }} /> {name}
                </label>
              ))}
            </div>
          </>}
          {tab === 'API keys' && <>
            <p className="hint">Keys are tested with a real request, then stored in Windows Credential Manager. Saved keys are
              never shown again.</p>
            <fieldset>
              <legend>Google (Gmail and Calendar) {settings.keys.GOOGLE_REFRESH_TOKEN ? '✓ signed in' : ''}</legend>
              <p className="hint">In <a href="https://console.cloud.google.com" target="_blank" rel="noreferrer">Google Cloud</a>,
                make a Desktop app OAuth client, switch on the Gmail and Calendar APIs, and add your own email under
                Test users. {settings.keys.GOOGLE_CLIENT_ID ? 'Your client is saved: leave the boxes empty to try again.' : ''}
                {' '}While the app is in Testing, Google signs you out every 7 days.</p>
              {[['client_id', 'Client ID', 'text'], ['client_secret', 'Client secret', 'password']].map(([name, label, type]) => (
                <label className="field" key={name}><span>{label}</span>
                  <input type={type} autoComplete="off" value={google[name]}
                    onChange={(e) => setGoogle({ ...google, [name]: e.target.value })} /></label>
              ))}
              <button disabled={(waiting !== null && waiting === (keyResult ?? false)) ||
                  !(settings.keys.GOOGLE_CLIENT_ID || (google.client_id && google.client_secret))}
                onClick={() => {
                  send('google_sign_in', google)
                  setWaiting(keyResult ?? false)
                }}>Sign in with Google</button>
              {waiting !== null && waiting === (keyResult ?? false) &&
                <p className="hint">Finish in the browser window that just opened. I'll wait up to three minutes.</p>}
              {keyResult?.name === 'GOOGLE' && keyResult !== waiting && <p className={keyResult.ok ? 'ok' : 'bad'}>{keyResult.detail}</p>}
            </fieldset>
            {SERVICES.map(([name, label, link]) => (
              <div className="key" key={name}>
                <label className="field">
                  <span><a href={link} target="_blank" rel="noreferrer">{label}</a> {settings.keys[name] ? '✓ saved' : ''}</span>
                  <input type="password" autoComplete="off" value={keys[name] || ''} placeholder="paste key"
                    onChange={(e) => setKeys({ ...keys, [name]: e.target.value })} />
                </label>
                <button disabled={!keys[name]} onClick={() => {
                  send('set_key', { name, value: keys[name] })
                  setKeys({ ...keys, [name]: '' })
                }}>Test and save</button>
                {settings.keys[name] && <button onClick={() => send('set_key', { name, value: '' })}>Remove</button>}
                {keyResult?.name === name && <p className={keyResult.ok ? 'ok' : 'bad'}>{keyResult.detail}</p>}
              </div>
            ))}
          </>}
          {tab === 'General' && <>
            {field('Performance mode (no particles)', 'ui', 'performance_mode', 'checkbox')}
            {field('Alert sounds', 'ui', 'sounds', 'checkbox')}
            <label className="field"><span>City for weather</span>
              <input value={draft.city} onChange={(e) => set('city', null, e.target.value)} /></label>
            {field('Describe screen with cloud models', 'vision', 'cloud', 'checkbox')}
            <p className="hint">Off: screenshots never leave this PC; screen questions use on-device text recognition.</p>
          </>}
        </div>
        {tab !== 'API keys' && <footer><button className="primary" onClick={save}>{saved ? 'Saved ✓' : 'Save'}</button></footer>}
      </div>
    </div>
  )
}
