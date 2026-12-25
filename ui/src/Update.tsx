import { useState } from 'react';
import { send } from './socket';
import { useHud } from './store';
import { KEY_STORE } from './text';

const act = (action: 'check' | 'install' | 'page') => send({ type: 'update.action', action });

/** Settings, General: which version this is, and the way to the next one. */
export function UpdateRow({ version, automatic, onAutomatic }: { version: string; automatic: boolean; onAutomatic: (on: boolean) => void }) {
  const update = useHud((s) => s.update);
  const [key, setKey] = useState('');
  const state = update?.state;
  const busy = state === 'checking' || state === 'downloading' || state === 'ready';
  return (
    <div className="field">
      <div className="card__head">
        <strong>Version {version}</strong>
        {state === 'available'
          ? <button className="btn btn--primary" type="button" onClick={() => act('install')}>Update to {update?.version} and restart</button>
          : state === 'waiting'
          ? <button className="btn btn--primary" type="button" onClick={() => act('install')}>Restart now</button>
          : <button className="btn" type="button" disabled={busy} onClick={() => act('check')}>{state === 'checking' ? 'Looking…' : 'Check for updates'}</button>}
      </div>
      <p className="field__help" role="status">
        {state === 'current' && 'This is the newest version.'}
        {state === 'available' && `${Math.max(1, Math.round((update?.size ?? 0) / 1e6))} MB. Your settings and conversations stay, and the old files are kept in a folder beside Jarvis.`}
        {state === 'waiting' && `Jarvis ${update?.version} is ready. It is installed the next time Jarvis starts.`}
        {state === 'downloading' && `Downloading ${update?.version}: ${update?.percent ?? 0}%`}
        {state === 'ready' && 'Jarvis closes now. A small window shows the progress and opens it again.'}
        {(state === 'failed' || state === 'signin') && update?.error}
      </p>
      {(state === 'available' || state === 'waiting') && update?.notes && <details><summary>What is new</summary><p className="field__help" style={{ whiteSpace: 'pre-wrap' }}>{update.notes}</p></details>}
      {state === 'signin' && (
        <form className="field__row" onSubmit={(e) => { e.preventDefault(); if (key.trim() && send({ type: 'secret.set', provider: 'github', value: key.trim() })) { setKey(''); act('check'); } }}>
          <input type="password" aria-label="GitHub key" autoComplete="off" spellCheck={false} value={key} placeholder={`GitHub key that may read the project, kept in ${KEY_STORE}`} onChange={(e) => setKey(e.target.value)} />
          <button className="btn btn--primary" type="submit" disabled={!key.trim()}>Save</button>
        </form>
      )}
      {(state === 'failed' || state === 'signin') && <button className="btn" type="button" onClick={() => act('page')}>Open the download page</button>}
      <label className="check">
        <input type="checkbox" checked={automatic} onChange={(e) => onAutomatic(e.target.checked)} />
        <span><strong>Install updates automatically</strong>
          <small>Jarvis looks once a day, downloads quietly and updates itself the next time it starts.</small></span>
      </label>
    </div>
  );
}
