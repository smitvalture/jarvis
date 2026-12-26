import { useEffect, useState } from 'react';
import type { LocalModel, ModelPull } from './protocol';
import { send } from './socket';
import { useHud } from './store';

const act = (action: 'list' | 'pull' | 'cancel' | 'delete' | 'reset', name = '') => send({ type: 'models.action', action, name });
const gb = (n: number) => `${n.toFixed(1)} GB`;

/** The models that run on this computer: what fits, the one that suits it best, download, use and delete. */
export function LocalModels({ setup = false }: { setup?: boolean }) {
  const state = useHud((s) => s.models);
  const online = useHud((s) => s.conn === 'online');
  const [other, setOther] = useState('');
  useEffect(() => { if (online) act('list'); }, [online]);
  // First start: one that is here already is taken, instead of asking for a download
  const mine = setup && state && !state.used && !state.pull ? state.models.find((m) => m.installed && m.maker && m.fit !== 'no')?.name : undefined;
  useEffect(() => { if (mine) act('pull', mine); }, [mine]);
  if (!state) return <p className="muted" role="status">Looking at this computer…</p>;
  if (state.ollama !== 'ok') return <OllamaMissing missing={state.ollama === 'missing'} />;

  const { models, computer: pc, used, pull, error } = state;
  const listed = models.filter((m) => m.name !== pull?.name); // that one stands on top, with its progress
  const fits = listed.filter((m) => m.installed || m.fit !== 'no');
  const big = listed.filter((m) => !m.installed && m.fit === 'no');
  const first = fits.filter((m) => m.best || m.installed);
  const rest = fits.filter((m) => !m.best && !m.installed);
  const best = models.find((m) => m.best);
  const row = (m: LocalModel) => <Row key={m.name} m={m} used={m.name === used} busy={!!pull} />;
  return (
    <div className="lm">
      <p className="field__help">
        This computer has {Math.round(pc.memory / 1.0737)} GB of memory{pc.graphics ? ` and a graphics card with ${Math.round(pc.graphics / 1.0737)} GB` : ''}.{' '}
        {best ? 'The recommended model leaves enough room for your other programs.' : 'That is little for a model of its own, so your Claude subscription suits it better.'}
      </p>
      {error && <p className="callout callout--warn" role="alert">{error}</p>}
      {pull && <ul className="lm__list"><li><Progress pull={pull} /></li></ul>}
      <ul className="lm__list">{first.map(row)}</ul>
      {rest.length > 0 && <details open={first.length === 0 && !pull}><summary>Other models for this computer ({rest.length})</summary><ul className="lm__list">{rest.map(row)}</ul></details>}
      {!setup && big.length > 0 && (
        <details><summary>Too big for this computer ({big.length})</summary>
          <ul className="lm__list">{big.map((m) => <li key={m.name}><div className="lm__text"><strong>{m.title}</strong><small>{m.maker}, {gb(m.size)}</small></div></li>)}</ul>
        </details>
      )}
      {!setup && (
        <>
          <form className="field__row" onSubmit={(e) => { e.preventDefault(); if (other.trim() && act('pull', other.trim())) setOther(''); }}>
            <input type="text" aria-label="Another model" spellCheck={false} maxLength={200} value={other} placeholder="Another name from ollama.com, such as qwen3.5:9b" onChange={(e) => setOther(e.target.value)} />
            <button className="btn" type="submit" disabled={!other.trim() || !!pull}>Download</button>
          </form>
          <div className="field__row">
            <a className="btn btn--ghost" href="https://ollama.com/search?c=tools" target="_blank" rel="noreferrer">See all open models</a>
            {best && best.name !== used && <button className="btn" type="button" disabled={!!pull} onClick={() => act('reset')}>Reset to recommended</button>}
          </div>
        </>
      )}
    </div>
  );
}

function Row({ m, used, busy }: { m: LocalModel; used: boolean; busy: boolean }) {
  const [sure, setSure] = useState(false);
  return (
    <li className={used ? 'is-used' : undefined}>
      <div className="lm__text">
        <strong>{m.title}{m.best && <em>Recommended</em>}</strong>
        <small>{[m.maker, gb(m.size)].filter(Boolean).join(', ')}{m.about && `. ${m.about}`}</small>
        {m.fit !== 'good' && <small className="warn">Heavy for this computer: other programs may slow down.</small>}
        {sure && <small className="warn" role="alert">Delete it? This frees {gb(m.size)}. Other programs that use Ollama lose it too. You can download it again.</small>}
      </div>
      {sure ? (
        <div className="lm__do">
          <button className="btn btn--danger" type="button" onClick={() => { setSure(false); act('delete', m.name); }}>Delete</button>
          <button className="btn" type="button" autoFocus onClick={() => setSure(false)}>Keep</button>
        </div>
      ) : (
        <div className="lm__do">
          {used ? <span className="ok">In use</span>
            : <button className={`btn${m.best ? ' btn--primary' : ''}`} type="button" disabled={!m.installed && busy} onClick={() => act('pull', m.name)} aria-label={`${m.installed ? 'Use' : 'Download'} ${m.title}`}>{m.installed ? 'Use' : 'Download'}</button>}
          {m.installed && <button className="btn btn--ghost" type="button" onClick={() => setSure(true)} aria-label={`Delete ${m.title}`}>Delete</button>}
        </div>
      )}
    </li>
  );
}

function Progress({ pull }: { pull: ModelPull }) {
  return (
    <>
      <div className="lm__text">
        <strong>Downloading {pull.title}</strong>
        <progress max={100} value={pull.percent} aria-label={`Downloading ${pull.title}`} />
        <small>{pull.percent}%{pull.size > 0 && ` of ${gb(pull.size)}`}. You can go on in the meantime.</small>
      </div>
      <div className="lm__do"><button className="btn" type="button" onClick={() => act('cancel')}>Stop</button></div>
    </>
  );
}

function OllamaMissing({ missing }: { missing: boolean }) {
  return (
    <div className="lm">
      <p className="callout">{missing ? 'The AI on this computer needs Ollama, a free program. Install it and open it once, then come back here.' : 'Ollama is installed but doesn\'t answer. Open it, then look again.'}</p>
      <div className="field__row">
        {missing && <a className="btn btn--primary" href="https://ollama.com/download" target="_blank" rel="noreferrer">Get Ollama</a>}
        <button className="btn" type="button" onClick={() => act('list')}>Look again</button>
      </div>
    </div>
  );
}
