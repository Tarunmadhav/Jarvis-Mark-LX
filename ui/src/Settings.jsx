import { useEffect, useState } from 'react'
import Usage from './Usage.jsx'

const TABS = ['Character', 'Listening', 'AI models', 'Usage', 'Permissions', 'Privacy', 'Home and brief', 'Other keys', 'General']
const ABOUT = {
  gemini: ['Free with a Google account. On the free plan, Google may use what you send to improve its products.', 'https://aistudio.google.com/apikey'],
  nim: ['Free, with a limit per minute.', 'https://build.nvidia.com'],
  groq: ['Free and very quick, with a limit per minute and per day.', 'https://console.groq.com/keys'],
  openrouter: ['Only its free models are used, with a limit per day.', 'https://openrouter.ai/settings/keys'],
  sambanova: ['Free for 20 requests a day.', 'https://cloud.sambanova.ai/apis'],
  cohere: ['A free trial key gives about 1,000 requests a month, for personal use only.', 'https://dashboard.cohere.com/api-keys'],
  freellmapi: ['A free app you run on this PC. It joins the free plans of many services behind one key.', 'https://github.com/tashfeenahmed/freellmapi'],
  custom: ['Any service that works like OpenAI: LM Studio, Mistral, Cloudflare and many more. Give its address, a model name, and a key if it needs one.', ''],
  ollama: ['Works without internet. While you use this one, nothing you say goes to a cloud AI. Slower to answer.', ''],
}
const SERVICES = [
  ['TELEGRAM_BOT_TOKEN', 'Telegram bot, to reach me from your phone (optional)', 'https://t.me/BotFather'],
  ['HOME_ASSISTANT_TOKEN', 'Home Assistant (optional)', 'https://www.home-assistant.io/docs/authentication'],
  ['HF_TOKEN', 'Hugging Face (optional)', 'https://huggingface.co/settings/tokens'],
  ['BRAVE_API_KEY', 'Brave Search (optional)', 'https://brave.com/search/api'],
  ['OPENWEATHER_API_KEY', 'OpenWeatherMap (optional, the weather works without it)', 'https://openweathermap.org/api'],
  ['PICOVOICE_ACCESS_KEY', 'Picovoice (optional, not open source)', 'https://console.picovoice.ai'],
]

// Addresses that answered on 23 December 2026. Anything else that works like OpenAI can be typed in.
const KNOWN = {
  'Mistral': 'https://api.mistral.ai/v1', 'Cerebras': 'https://api.cerebras.ai/v1', 'GitHub Models': 'https://models.github.ai/inference', 'Hugging Face': 'https://router.huggingface.co/v1',
  'DeepSeek (paid)': 'https://api.deepseek.com/v1', 'OpenAI (paid)': 'https://api.openai.com/v1', 'Together (paid)': 'https://api.together.xyz/v1', 'Groq 2': 'https://api.groq.com/openai/v1',
  'OpenRouter 2': 'https://openrouter.ai/api/v1', 'LM Studio': 'http://localhost:1234/v1', 'LiteLLM': 'http://localhost:4000/v1',
}

function OwnService({ send, result }) {
  const [form, setForm] = useState({ name: '', url: '', key: '', model: '' })
  const [sent, setSent] = useState(null) // the result shown before this try
  const busy = sent !== null && sent === (result ?? false)
  const answer = sent !== null && !busy ? result : null
  const put = (name) => (e) => setForm({ ...form, [name]: e.target.value })
  useEffect(() => { if (answer?.ok) setForm({ name: '', url: '', key: '', model: '' }) }, [answer])
  return (
    <form className="service own" onSubmit={(e) => { e.preventDefault(); setSent(result ?? false); send('add_service', form) }}>
      <h3>Add your own AI service</h3>
      <p className="hint">Any API that works like OpenAI's, as many as you like. A router app such as FreeLLMAPI or LiteLLM works too. Leave the model empty to see which there are.</p>
      <div className="key">
        <select aria-label="Known services" value="" onChange={(e) => setForm({ ...form, name: e.target.value.replace(' (paid)', ''), url: KNOWN[e.target.value], model: '' })}>
          <option value="">Pick a known one, or type below</option>
          {Object.keys(KNOWN).map((n) => <option key={n}>{n}</option>)}
        </select>
        <input required aria-label="Name" placeholder="Name, to say “switch to …”" maxLength={30} value={form.name} onChange={put('name')} />
      </div>
      <div className="key"><input required aria-label="Address" placeholder="Address, like https://api.example.com/v1" value={form.url} onChange={put('url')} /></div>
      <div className="key">
        <input type="password" autoComplete="off" aria-label="API key" placeholder="API key (none for an app on this PC)" value={form.key} onChange={put('key')} />
        {answer?.models?.length ? <select aria-label="Model" value={form.model} onChange={put('model')}>
          <option value="">Pick a model ({answer.models.length})</option>
          {answer.models.map((m) => <option key={m}>{m}</option>)}
        </select> : <input aria-label="Model" placeholder="Model name, or empty" value={form.model} onChange={put('model')} />}
        <button className="primary" disabled={busy}>{busy ? 'Trying it…' : 'Test and add'}</button>
      </div>
      {answer && <p role="status" className={answer.ok ? 'ok' : answer.models.length ? '' : 'bad'}>{answer.detail}</p>}
    </form>
  )
}

export default function Settings({ usage, days, settings, start, note, models, keyResult, send, onClose }) {
  const [tab, setTab] = useState(start)
  const [places, setPlaces] = useState({}) // addresses being typed
  const [draft, setDraft] = useState(() => structuredClone(settings.config))
  const [keys, setKeys] = useState({})
  const [saved, setSaved] = useState(false)
  const [google, setGoogle] = useState({ client_id: '', client_secret: '' })
  const [faceName, setFaceName] = useState('')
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
          onChange={(e) => set(section, name, ['number', 'range'].includes(type) ? Number(e.target.value) : e.target.value)} />
      )}
    </label>
  )
  const keyBox = (name, label) => (
    <div className="key">
      <input type="password" autoComplete="off" aria-label={`Key for ${label}`} value={keys[name] || ''} placeholder={settings.keys[name] ? 'A key is saved. Paste a new one to replace it' : 'Paste the key here'}
        onChange={(e) => setKeys({ ...keys, [name]: e.target.value })} />
      <button disabled={!keys[name]} onClick={() => {
        send('set_key', { name, value: keys[name] })
        setKeys({ ...keys, [name]: '' })
      }}>Test and save</button>
      {settings.keys[name] && <button onClick={() => send('set_key', { name, value: '' })}>Remove</button>}
      {keyResult?.name === name && <p className={keyResult.ok ? 'ok' : 'bad'}>{keyResult.detail}</p>}
    </div>
  )
  const save = () => {
    send('set_settings', { ...draft, brief: { ...draft.brief, feeds: draft.brief.feeds.map((f) => f.trim()).filter(Boolean) } })
    setSaved(true)
  }
  const askFirst = new Set(draft.permissions.ask_first)
  const bench = settings.voice_bench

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
          {tab === 'Character' && <>
            <label className="field"><span>Who answers</span>
              <select value={draft.persona.active} onChange={(e) => set('persona', 'active', e.target.value)}>
                {Object.entries(settings.personas).map(([id, p]) => <option key={id} value={id}>{p.name}</option>)}
              </select></label>
            <p className="hint">{settings.personas[draft.persona.active].about}</p>
            {field('What should I call you? Leave empty for nothing', 'persona', 'address', 'text', { maxLength: 24 })}
            <label className="field"><span>Voice engine</span>
              <select value={draft.voice.engine} onChange={(e) => set('voice', 'engine', e.target.value)}>
                <option value="auto">Automatic, the best one that is quick enough</option>
                <option value="qwen">Qwen3-TTS{bench.qwen ? `, starts after ${(bench.qwen.first_ms / 1000).toFixed(1)} s on this PC${bench.qwen.first_ms > 3000 ? ', too slow, so Kokoro speaks instead' : ''}` : ''}</option>
                <option value="kokoro">Kokoro{bench.kokoro ? `, starts after ${(bench.kokoro.first_ms / 1000).toFixed(1)} s on this PC` : ''}</option>
                <option value="piper">Piper, the lightest</option>
              </select></label>
            <p className="hint">{settings.voice_engine ? `Speaking now with ${settings.voice_engine}.` : 'No voice is loaded yet.'}</p>
            {field(`Speed, ${draft.voice.speed}`, 'voice', 'speed', 'range', { min: 0.7, max: 1.4, step: 0.05 })}
            {field(`Pitch, ${draft.voice.pitch} semitones`, 'voice', 'pitch', 'range', { min: -5, max: 5, step: 0.5 })}
            {field('Expressive voice (Maya1: laughs and sighs, slow on this PC)', 'voice', 'expressive', 'checkbox')}
            {field('Speak replies aloud', 'voice', 'speak_replies', 'checkbox')}
            <p className="hint">A new engine takes effect after a restart. Everything else changes at once.</p>
          </>}
          {tab === 'Listening' && <>
            {field('Use the microphone', 'voice', 'enabled', 'checkbox')}
            {field('Wake word', 'voice', 'wake_word')}
            {field(`Wake sensitivity threshold, ${draft.voice.wake_threshold} (lower hears more)`, 'voice', 'wake_threshold', 'range', { min: 0.2, max: 0.9, step: 0.05 })}
            {field('Stop talking when I talk', 'voice', 'barge_in', 'checkbox')}
            {field('Conversation mode: keep listening after each reply', 'voice', 'conversational', 'checkbox')}
            <label className="field"><span>Wake engine</span>
              <select value={draft.voice.wake_engine} onChange={(e) => set('voice', 'wake_engine', e.target.value)}>
                <option value="openwakeword">Built in (free, runs on this PC)</option>
                <option value="porcupine">Porcupine (needs a Picovoice key)</option>
              </select></label>
            <div className="service">
              <h3>Your voice<em>{settings.knows_voice ? 'Known' : 'Not known yet'}</em></h3>
              <p className="hint">{settings.knows_voice ? 'A spoken yes or a permission only counts when it is you. What I learnt stays on this PC.'
                : 'At the moment anyone in the room, or a film, can say yes to me. Teach me your voice and only yours counts. It takes about twenty seconds of talking.'}</p>
              <div className="key">
                <button className="primary" disabled={!settings.voice_running} onClick={() => { send('action', { name: 'voice_enroll' }); onClose() }}>{settings.knows_voice ? 'Learn it again' : 'Teach me your voice'}</button>
                {settings.knows_voice && <button onClick={() => { send('action', { name: 'voice_forget' }); onClose() }}>Forget it</button>}
              </div>
            </div>
            {field('Speech recognition model', 'voice', 'stt_model')}
            <label className="field"><span>Languages</span>
              <select value={{ en: 'English', hi: 'Hindi', te: 'Telugu' }[settings.config.voice.language]} onChange={(e) => { send('action', { name: 'language_set', args: { name: e.target.value } }); onClose() }}>
                <option value="English">English</option>
                <option value="Hindi">English and Hindi</option>
                <option value="Telugu">English and Telugu (I mishear short sentences)</option>
              </select></label>
            {field('Push-to-talk keys', 'voice', 'ptt_hotkey')}
            {field('Keys for the text you have selected', 'hotkeys', 'selection')}
            <p className="hint">The microphone switch, wake engine, recognition model and keys take effect after a restart.</p>
          </>}
          {tab === 'AI models' && <>
            <p className="hint">The built-in ones all have free plans, so add as many as you like. I ask the first, and the others step in when it is slow or used up.
              You can also just say “switch to Gemini” or “use the local model”.</p>
            <button className="everyday" disabled={!settings.ai.now.chosen} onClick={() => send('action', { name: 'model_use', args: { name: 'automatic' } })}>
              {settings.ai.now.chosen ? 'Go back to automatic' : `Automatic is on, with ${settings.ai.now.label || 'nothing yet'} first`}</button>
            {note && <p role="status">{note}</p>}
            <OwnService send={send} result={keyResult?.name === 'OWN' ? keyResult : null} />
            {settings.ai.services.filter((s) => s.id !== 'custom' || s.url).map((s) => {
              const [about, link] = ABOUT[s.id] ?? [`${s.url}, model ${s.model}`, '']
              const using = settings.ai.now.chosen && settings.ai.now.provider === s.id
              return (
                <section className={`service ${using ? 'using' : ''}`} key={s.id}>
                  <h3>{s.label[0].toUpperCase() + s.label.slice(1)}<em>{using ? 'In use' : s.ready ? 'Ready' : 'Not set up'}</em></h3>
                  <p className="hint">{about} {link && <a href={link} target="_blank" rel="noreferrer">{s.key ? 'Get a key' : 'Get it'}</a>}</p>
                  {(s.id === 'freellmapi' || s.id === 'custom') && <div className="key">
                    <input aria-label={`Address of ${s.label}`} placeholder="http://localhost:3001/v1" value={places[s.id]?.url ?? s.url}
                      onChange={(e) => setPlaces({ ...places, [s.id]: { ...places[s.id], url: e.target.value } })} />
                    <input aria-label={`Model name for ${s.label}`} placeholder="model name" value={places[s.id]?.model ?? s.model}
                      onChange={(e) => setPlaces({ ...places, [s.id]: { ...places[s.id], model: e.target.value } })} />
                    <button disabled={!places[s.id]} onClick={() => {
                      const { url = s.url, model = s.model } = places[s.id]
                      send('set_service', { id: s.id, url, model })
                      if (model) setDraft((d) => ({ ...d, models: { ...d.models, quick: { ...d.models.quick, [s.id]: model }, plan: { ...d.models.plan, [s.id]: model } } }))
                      setPlaces({ ...places, [s.id]: undefined })
                    }}>Save address</button>
                  </div>}
                  {s.key && keyBox(s.key, s.label)}
                  {s.ready && <div className="key">
                    <button className={using ? '' : 'primary'} disabled={using && !settings.ai.now.model} onClick={() => send('action', { name: 'model_use', args: { name: s.id } })}>{using ? 'Its usual model' : 'Use this one'}</button>
                    {!models[s.id] ? <button onClick={() => send('get_models', { id: s.id })}>Show its models</button> : (
                      <select aria-label={`Models of ${s.label}`} value="" onChange={(e) => send('action', { name: 'model_use', args: { name: `${s.id}: ${e.target.value}` } })}>
                        <option value="">Pick a model ({models[s.id].length})</option>
                        {models[s.id].map((m) => <option key={m}>{m}</option>)}
                      </select>)}
                    {using && <span className="hint">{settings.ai.now.model}</span>}
                    {s.own && <button onClick={() => send('remove_service', { id: s.id })}>Remove</button>}
                  </div>}
                </section>
              )
            })}
            <details>
              <summary>Fine tuning: order and models per kind of work</summary>
              {['quick', 'plan', 'vision'].map((task) => (
                <fieldset key={task}>
                  <legend>{task === 'quick' ? 'Quick commands' : task === 'plan' ? 'Planning and reasoning' : 'Vision'}</legend>
                  <label className="field"><span>Try in this order</span>
                    <input value={draft.routes[task].join(', ')}
                      onChange={(e) => set('routes', task, e.target.value.split(',').map((s) => s.trim()).filter(Boolean))} /></label>
                  {draft.friday_routes[task] && <label className="field"><span>Friday's order</span>
                    <input value={draft.friday_routes[task].join(', ')}
                      onChange={(e) => set('friday_routes', task, e.target.value.split(',').map((s) => s.trim()).filter(Boolean))} /></label>}
                  {Object.keys(draft.models[task]).map((p) => (
                    <label className="field" key={p}>
                      <span>{p} {settings.providers[p] ? '' : '(not set up)'}</span>
                      <input value={draft.models[task][p]}
                        onChange={(e) => set('models', task, { ...draft.models[task], [p]: e.target.value })} />
                    </label>
                  ))}
                </fieldset>
              ))}
            </details>
          </>}
          {tab === 'Usage' && <Usage usage={usage} days={days} services={settings.ai.services} send={send} />}
          {tab === 'Permissions' && <>
            <p className="hint">I always ask before deleting, sending mail, installing apps, running commands, touching system settings, using face
              recognition, controlling your home, or pairing a phone, unless you tell me: "you have my permission". For everything below, you decide.</p>
            {draft.permissions.granted.length > 0 && <fieldset>
              <legend>You said I always have permission for</legend>
              <ul className="asks">
                {draft.permissions.granted.map((name) => (
                  <li key={name}>
                    <span>{settings.granted_actions[name] ?? name}</span>
                    <button onClick={() => set('permissions', 'granted', draft.permissions.granted.filter((n) => n !== name))}>Ask me again</button>
                  </li>
                ))}
              </ul>
            </fieldset>}
            <button className="everyday primary" disabled={!askFirst.size} onClick={() => set('permissions', 'ask_first', [])}>
              {askFirst.size ? `Just do all of these without asking (${askFirst.size} ask first now)` : 'I do all of these without asking'}</button>
            <ul className="asks">
              {Object.entries(settings.modify_actions).map(([name, what]) => (
                <li key={name}>
                  <span>{what.split(/[;(:]/)[0]}</span>
                  {[['Just do it', false], ['Ask me first', true]].map(([label, ask]) => (
                    <button key={label} aria-pressed={askFirst.has(name) === ask} onClick={() => {
                      const next = new Set(askFirst)
                      if (ask) next.add(name)
                      else next.delete(name)
                      set('permissions', 'ask_first', [...next])
                    }}>{label}</button>
                  ))}
                </li>
              ))}
            </ul>
            {field('Seconds to answer before I take it as a no', 'permissions', 'confirm_timeout', 'number', { min: 10, max: 300 })}
          </>}
          {tab === 'Privacy' && <>
            <fieldset>
              <legend>Faces</legend>
              <p className="hint">I only learn a face when that person agrees, and only on this PC. I never name anyone else.</p>
              <p>{settings.faces.length ? `I know ${settings.faces.join(', ')}.` : 'I don\'t know any faces.'}</p>
              <div className="tools">
                <input value={faceName} onChange={(e) => setFaceName(e.target.value)} placeholder="Name" aria-label="Name of the person at the camera" maxLength={60} />
                <button disabled={!faceName.trim()} onClick={() => { send('action', { name: 'face_enroll', args: { name: faceName.trim() } }); onClose() }}>Learn this face</button>
                <button className="danger" disabled={!settings.faces.length} onClick={() => send('face_wipe')}>Delete all face data</button>
              </div>
            </fieldset>
            <fieldset>
              <legend>Phone</legend>
              <p>{settings.remote.on ? 'Your phone is paired.' : 'No phone is paired.'}</p>
              <div className="tools">
                {settings.remote.on ? <button onClick={() => send('action', { name: 'remote_off' })}>Disconnect the phone</button>
                  : <button disabled={!settings.keys.TELEGRAM_BOT_TOKEN} onClick={() => { send('action', { name: 'remote_pair' }); onClose() }}>Pair a phone</button>}
                {!settings.keys.TELEGRAM_BOT_TOKEN && <span className="hint">Add a Telegram bot token under Other keys first.</span>}
              </div>
            </fieldset>
            {field('Watch for threats: new programs, USB drives, startup changes', 'sentinel', 'enabled', 'checkbox')}
            {field('Let cloud models see camera pictures', 'camera', 'cloud', 'checkbox')}
            {field('Let cloud models see screenshots', 'vision', 'cloud', 'checkbox')}
            {field('Camera number', 'camera', 'index', 'number', { min: 0, max: 9 })}
            <p className="hint">With both cloud boxes off, pictures never leave this PC. The threat watch switch takes effect after a restart.</p>
          </>}
          {tab === 'Home and brief' && <>
            {field('Read my brief every day at (empty for never)', 'brief', 'daily_at', 'time')}
            <label className="field"><span>News feeds, one per line</span>
              <textarea rows={3} value={draft.brief.feeds.join('\n')} onChange={(e) => set('brief', 'feeds', e.target.value.split('\n'))} /></label>
            {field('Home Assistant address', 'home', 'url', 'url', { placeholder: 'http://homeassistant.local:8123' })}
            <p className="hint">To set up a scene, just tell me: “When I say good evening, play lo-fi and open Spotify.”</p>
          </>}
          {tab === 'Other keys' && <>
            <p className="hint">Keys are tested with a real request, then stored in Windows Credential Manager. Saved keys are
              never shown again.</p>
            <fieldset>
              <legend>Google (Gmail, Calendar and Drive) {settings.keys.GOOGLE_REFRESH_TOKEN ? '✓ signed in' : ''}</legend>
              <p className="hint">In <a href="https://console.cloud.google.com" target="_blank" rel="noreferrer">Google Cloud</a>,
                make a Desktop app OAuth client, switch on the Gmail, Calendar and Drive APIs, and add your own email under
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
              <section className="service" key={name}>
                <h3><a href={link} target="_blank" rel="noreferrer">{label}</a></h3>
                {keyBox(name, label)}
              </section>
            ))}
          </>}
          {tab === 'General' && <>
            {field('Performance mode (no glow or particles)', 'ui', 'performance_mode', 'checkbox')}
            {field('Sounds for alerts and state changes', 'ui', 'sounds', 'checkbox')}
            <label className="field"><span>City for weather</span>
              <input value={draft.city} onChange={(e) => set('city', null, e.target.value)} /></label>
          </>}
        </div>
        {!['Other keys', 'Usage'].includes(tab) && <footer><button className="primary" onClick={save}>{saved ? 'Saved ✓' : 'Save'}</button></footer>}
      </div>
    </div>
  )
}
