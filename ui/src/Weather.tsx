import { useEffect, useId, useState, type FormEvent, type ReactNode } from 'react';
import { CloudSun, LocateFixed, RefreshCw, Search, TriangleAlert } from 'lucide-react';
import { Block, Num } from './Hud';
import type { WeatherDay, WeatherHour, WeatherReport } from './protocol';
import { send } from './socket';
import { useHud } from './store';

// US EPA index bands and their standard colours (the colour is the meaning here, so it is not themed).
const AQI_BANDS: { upTo: number; label: string; color: string }[] = [
  { upTo: 50, label: 'Good', color: '#3ddc84' },
  { upTo: 100, label: 'Moderate', color: '#ffd84a' },
  { upTo: 150, label: 'Sensitive groups', color: '#ff9a3c' },
  { upTo: 200, label: 'Unhealthy', color: '#ff5a5a' },
  { upTo: 300, label: 'Very unhealthy', color: '#b56bff' },
  { upTo: 500, label: 'Hazardous', color: '#c0395a' },
];
export const aqiBand = (aqi: number) => AQI_BANDS.find((b) => aqi <= b.upTo) ?? AQI_BANDS[AQI_BANDS.length - 1];
// India's National AQI (CPCB) and the European index use their own bands; the colours keep the same meaning.
const SCALE_STEPS: Record<string, number[]> = { us: [50, 100, 150, 200, 300, 500], in: [50, 100, 200, 300, 400, 500], eu: [20, 40, 60, 80, 100, 150] };
export const scaleColor = (scale: string, value: number) => {
  const steps = SCALE_STEPS[scale] ?? SCALE_STEPS.us;
  const i = steps.findIndex((s) => value <= s);
  return AQI_BANDS[i === -1 ? AQI_BANDS.length - 1 : i].color;
};
/** The index a place reads by default (Indian scale in India), falling back to the US figure. */
export const mainAir = (air: WeatherReport['air']) => {
  if (!air) return null;
  const p = air.primary;
  if (p && p.value !== null) return { id: p.id, label: p.label, value: p.value, category: p.category, advice: p.advice, color: scaleColor(p.id, p.value), estimated: !!p.estimated };
  if (air.us_aqi === null) return null;
  return { id: 'us', label: 'US AQI', value: air.us_aqi, category: air.category, advice: air.advice, color: aqiBand(air.us_aqi).color, estimated: false };
};

const hourOf = (iso: string) => Number(iso.slice(11, 13)) + Number(iso.slice(14, 16)) / 60;
const clock = (iso: string | null | undefined) => (iso ? iso.slice(11, 16) : '—');
const round = (v: number | null | undefined, digits = 0) => (v === null || v === undefined ? '—' : v.toFixed(digits));
const weekday = (date: string, i: number) => (i === 0 ? 'Today' : new Date(`${date}T12:00`).toLocaleDateString(undefined, { weekday: 'short' }));

type Point = { x: number; y: number };
const path = (pts: Point[]) => pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');

function Tile({ value, label, sub, accent, delay = 0 }: { value: ReactNode; label: string; sub?: ReactNode; accent?: string; delay?: number }) {
  return (
    <div className="wx-tile" style={{ animationDelay: `${delay}ms`, ...(accent ? { ['--tile-accent' as string]: accent } : {}) }}>
      <b className="wx-tile__value">{value}</b>
      <span className="wx-tile__label">{label}</span>
      {sub !== undefined && <span className="wx-tile__sub">{sub}</span>}
    </div>
  );
}

/** Temperature line over the chance of rain, midnight to midnight, with sunrise, sunset and "now". */
export function DayChart({ hours, day, nowIso, unit }: { hours: WeatherHour[]; day: WeatherDay | undefined; nowIso: string; unit: string }) {
  const id = useId();
  const W = 720, H = 220, L = 34, R = 14, T = 26, B = 28;
  const temps = hours.map((h) => h.temperature).filter((v): v is number => v !== null);
  if (temps.length < 2) return <p className="muted">No hourly data for today.</p>;
  const lo = Math.min(...temps) - 1.5, hi = Math.max(...temps) + 1.5;
  const x = (h: number) => L + (h / 24) * (W - L - R);
  const y = (t: number) => T + (1 - (t - lo) / (hi - lo)) * (H - T - B);
  const yRain = (p: number) => H - B - (p / 100) * (H - T - B) * 0.55;
  const tempPts = hours.filter((h) => h.temperature !== null).map((h) => ({ x: x(hourOf(h.time)), y: y(h.temperature as number) }));
  const rainPts = hours.map((h) => ({ x: x(hourOf(h.time)), y: yRain(h.precip_chance ?? 0) }));
  const rainArea = `${path(rainPts)} L${rainPts[rainPts.length - 1].x} ${H - B} L${rainPts[0].x} ${H - B} Z`;
  const now = hourOf(nowIso);
  const peak = hours.reduce((a, b) => ((b.temperature ?? -99) > (a.temperature ?? -99) ? b : a));
  const wettest = hours.reduce((a, b) => ((b.precip_chance ?? 0) > (a.precip_chance ?? 0) ? b : a));
  const current = hours.find((h) => Math.floor(hourOf(h.time)) === Math.floor(now));
  return (
    <svg className="wx-chart" viewBox={`0 0 ${W} ${H}`} role="img"
      aria-label={`Today: peak ${round(peak.temperature)}${unit} at ${clock(peak.time)}, highest chance of rain ${wettest.precip_chance ?? 0}% at ${clock(wettest.time)}`}>
      <defs>
        <linearGradient id={`${id}-heat`} x1="0" x2="0" y1="1" y2="0">
          <stop offset="0" stopColor="var(--ion)" /><stop offset="1" stopColor="var(--amber)" />
        </linearGradient>
        <linearGradient id={`${id}-rain`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="var(--ion)" stopOpacity="0.5" /><stop offset="1" stopColor="var(--ion)" stopOpacity="0.03" />
        </linearGradient>
      </defs>
      {[0, 6, 12, 18, 24].map((h) => (
        <g key={h}>
          <line x1={x(h)} x2={x(h)} y1={T} y2={H - B} className="wx-chart__grid" />
          <text x={x(h)} y={H - 8} textAnchor="middle" className="wx-chart__axis">{String(h % 24).padStart(2, '0')}</text>
        </g>
      ))}
      <path d={rainArea} fill={`url(#${id}-rain)`} className="wx-chart__rain" />
      <path d={path(tempPts)} fill="none" stroke={`url(#${id}-heat)`} className="wx-chart__temp" pathLength={1} />
      {[['sunrise', day?.sunrise], ['sunset', day?.sunset]].map(([name, at]) => at && (
        <g key={name} className="wx-chart__sun">
          <line x1={x(hourOf(at))} x2={x(hourOf(at))} y1={T + 8} y2={H - B} />
          <text x={x(hourOf(at))} y={T + 2} textAnchor="middle">{name === 'sunrise' ? '↑' : '↓'} {clock(at)}</text>
        </g>
      ))}
      <text x={x(hourOf(peak.time))} y={y(peak.temperature as number) - 8} textAnchor="middle" className="wx-chart__mark">{round(peak.temperature)}°</text>
      {(wettest.precip_chance ?? 0) >= 20 && (
        <text x={x(hourOf(wettest.time))} y={yRain(wettest.precip_chance ?? 0) - 6} textAnchor="middle" className="wx-chart__mark wx-chart__mark--rain">{wettest.precip_chance}% rain</text>
      )}
      <g className="wx-chart__now">
        <line x1={x(now)} x2={x(now)} y1={T} y2={H - B} />
        {current?.temperature !== null && current?.temperature !== undefined && <circle cx={x(now)} cy={y(current.temperature)} r={4} />}
        <text x={Math.min(W - R - 16, x(now) + 6)} y={T + 12}>now</text>
      </g>
    </svg>
  );
}

/** A small 24-hour line with a "now" marker, for one reading (air quality, UV, feels-like, humidity). */
export function MiniChart({ title, hours, pick, nowIso, value, note, color, floor }: {
  title: string; hours: WeatherHour[]; pick: (h: WeatherHour) => number | null | undefined; nowIso: string;
  value: ReactNode; note?: string; color?: string; floor?: number;
}) {
  const W = 340, H = 110, L = 8, R = 8, T = 10, B = 20;
  const pts = hours.map((h) => ({ h: hourOf(h.time), v: pick(h) })).filter((p): p is { h: number; v: number } => p.v !== null && p.v !== undefined);
  const lo = Math.min(floor ?? Infinity, ...pts.map((p) => p.v));
  const hi = Math.max(...pts.map((p) => p.v), lo + 1);
  const x = (h: number) => L + (h / 24) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const now = hourOf(nowIso);
  const line = pts.map((p) => ({ x: x(p.h), y: y(p.v) }));
  const mean = pts.length ? pts.reduce((a, p) => a + p.v, 0) / pts.length : 0;
  return (
    <figure className="wx-mini" style={color ? { ['--mini' as string]: color } : undefined}>
      <figcaption><span>{title}</span><b>{value}</b>{note && <i>{note}</i>}</figcaption>
      {pts.length < 2 ? <p className="muted">No data</p> : (
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${title} over today, between ${Math.min(...pts.map((p) => p.v)).toFixed(0)} and ${Math.max(...pts.map((p) => p.v)).toFixed(0)}`}>
          <line x1={L} x2={W - R} y1={y(mean)} y2={y(mean)} className="wx-mini__ref" />
          <path d={`${path(line)} L${line[line.length - 1].x} ${H - B} L${line[0].x} ${H - B} Z`} className="wx-mini__fill" />
          <path d={path(line)} className="wx-mini__line" pathLength={1} />
          <line x1={x(now)} x2={x(now)} y1={T} y2={H - B} className="wx-mini__now" />
          {[0, 6, 12, 18, 24].map((h) => <text key={h} x={x(h)} y={H - 5} textAnchor={h === 0 ? 'start' : h === 24 ? 'end' : 'middle'}>{String(h).padStart(2, '0')}</text>)}
        </svg>
      )}
    </figure>
  );
}

/** The week: a high line above a low line, with rain chance and sunrise/sunset per day. */
export function WeekStrip({ days, unit, compact = false }: { days: WeatherDay[]; unit: string; compact?: boolean }) {
  const shown = days.slice(0, compact ? 5 : 7);
  const highs = shown.map((d) => d.high ?? 0), lows = shown.map((d) => d.low ?? 0);
  const lo = Math.min(...lows), hi = Math.max(...highs), span = Math.max(1, hi - lo);
  return (
    <ol className={`wx-week${compact ? ' wx-week--compact' : ''}`}>
      {shown.map((d, i) => (
        <li key={d.date} style={{ animationDelay: `${i * 60}ms` }}>
          <span className="wx-week__day">{weekday(d.date, i)}</span>
          <span className="wx-week__cond" title={d.condition}>{d.condition}</span>
          <span className="wx-week__bar" aria-hidden="true">
            <i style={{ left: `${(((d.low ?? lo) - lo) / span) * 100}%`, right: `${100 - (((d.high ?? hi) - lo) / span) * 100}%` }} />
          </span>
          <span className="wx-week__temps"><b>{round(d.high)}°</b> {round(d.low)}°<span className="sr-only">{unit}</span></span>
          <span className="wx-week__rain">{d.precip_chance ?? 0}%<span className="sr-only"> chance of rain</span></span>
          {!compact && <span className="wx-week__sun">{clock(d.sunrise)}–{clock(d.sunset)}</span>}
        </li>
      ))}
    </ol>
  );
}

/** Every reading as a tile, or `only` the named ones, smaller. */
export function WeatherTiles({ report, only }: { report: WeatherReport; only?: string[] }) {
  const { current: c, air, units, daily } = report;
  const today = daily[0];
  const t = units.temperature;
  const main = mainAir(air);
  const band = main ? { color: main.color } : null;
  const pm25 = air?.pollutants.find((p) => p.key === 'pm2_5');
  const tiles = [
    <Tile key="now" value={<><Num value={c.temperature ?? 0} />°</>} label="now" sub={c.condition.toLowerCase()} />,
    <Tile key="feel" value={<><Num value={c.feels_like ?? 0} />°</>} label="feels like" sub={`dew point ${round(c.dew_point)}°`} delay={40} />,
    <Tile key="range" value={`${round(today?.low)}–${round(today?.high)}°`} label="today" sub={`${t} · ${today?.daylight_hours ?? '—'} h daylight`} delay={80} />,
    <Tile key="aqi" value={main ? <Num value={main.value} /> : '—'} label={main ? `air · ${main.label}` : 'air quality'} sub={main ? `${main.category.toLowerCase()}${main.estimated ? ' · est.' : ''}` : 'not available here'} accent={band?.color} delay={120} />,
    <Tile key="pm" value={pm25?.value != null ? <Num value={pm25.value} /> : '—'} label="PM2.5" sub={pm25 ? pm25.unit : ''} accent={band?.color} delay={160} />,
    <Tile key="uv" value={round(c.uv_index, 1)} label="UV now" sub={`peak ${round(today?.uv_max)} · ${c.uv_category.toLowerCase()}`} delay={200} />,
    <Tile key="hum" value={<><Num value={c.humidity ?? 0} />%</>} label="humidity" sub={`cloud ${round(c.cloud_cover)}%`} delay={240} />,
    <Tile key="wind" value={<Num value={c.wind_speed ?? 0} />} label={`wind ${units.wind}`} sub={`${c.wind_compass} · gusts ${round(c.wind_gusts)}`} delay={280} />,
    <Tile key="rain" value={`${today?.precip_chance ?? 0}%`} label="rain today" sub={`${round(today?.precip_sum, 1)} ${units.precipitation}`} delay={320} />,
  ];
  return <div className={`wx-tiles${only ? ' wx-tiles--compact' : ''}`}>{only ? tiles.filter((tile) => only.includes(String(tile.key))) : tiles}</div>;
}

export function WeatherView() {
  const weather = useHud((s) => s.weather);
  const conn = useHud((s) => s.conn);
  const setLoading = useHud((s) => s.setWeatherLoading);
  const [place, setPlace] = useState('');
  const [query, setQuery] = useState('');
  const [units, setUnits] = useState<'metric' | 'imperial'>('metric');
  const report = weather.report;

  const load = (location: string, fresh = false, u = units) => {
    setLoading();
    send({ type: 'weather.get', location, units: u, fresh });
  };
  useEffect(() => {
    if (conn !== 'online') return;
    load(place);
    const id = window.setInterval(() => load(place), 10 * 60_000); // conditions move; keep the panel current while it is open
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conn, place, units]);

  const submit = (e: FormEvent) => { e.preventDefault(); setPlace(query.trim()); };
  const t = report?.units.temperature ?? '°C';

  return (
    <div className="view wx">
      <header className="view__head wx__head">
        <div>
          <h1><CloudSun size={18} aria-hidden="true" /> Weather</h1>
          <p className="muted">
            {report ? <>{report.place.name}{report.place.source === 'ip' && ' · located from your network'}{report.place.source === 'settings' && ' · your saved location'} · updated {clock(report.fetched_at)}</> : 'Current conditions, air quality and the week ahead.'}
          </p>
        </div>
        <form className="wx__search" onSubmit={submit} role="search">
          <label className="sr-only" htmlFor="wx-place">City</label>
          <input id="wx-place" type="search" value={query} placeholder="Another city…" maxLength={200} onChange={(e) => setQuery(e.target.value)} />
          <button className="btn" type="submit" disabled={!query.trim()}><Search size={13} aria-hidden="true" /> Look up</button>
          {place && <button className="btn" type="button" onClick={() => { setQuery(''); setPlace(''); }}><LocateFixed size={13} aria-hidden="true" /> My location</button>}
          <button className="btn" type="button" onClick={() => setUnits(units === 'metric' ? 'imperial' : 'metric')} aria-label={`Switch to ${units === 'metric' ? 'Fahrenheit and miles' : 'Celsius and kilometres'}`}>{units === 'metric' ? '°C' : '°F'}</button>
          <button className="btn" type="button" onClick={() => load(place, true)} disabled={weather.loading} aria-label="Refresh"><RefreshCw size={13} className={weather.loading ? 'spin' : ''} aria-hidden="true" /></button>
        </form>
      </header>

      {weather.error && <p className="wx__error" role="alert"><TriangleAlert size={14} aria-hidden="true" /> {weather.error}</p>}
      {!report && !weather.error && <p className="muted wx__wait" role="status">Reading the sky…</p>}

      {report && (
        <div className="wx__grid">
          <div className="wx__main">
            <WeatherTiles report={report} />
            {report.alerts && report.alerts.length > 0 && (
              <ul className="wx-notes" aria-label="Official alerts">
                {report.alerts.slice(0, 3).map((al) => <li key={al.title} className="wx-notes__item wx-notes__item--warning"><b>{al.source}</b><span>{al.title}</span></li>)}
              </ul>
            )}
            {report.advisories.length > 0 && (
              <ul className="wx-notes" aria-label="Advisories">
                {report.advisories.map((n) => (
                  <li key={n.title} className={`wx-notes__item wx-notes__item--${n.level}`}><b>{n.title}</b><span>{n.text}</span></li>
                ))}
              </ul>
            )}
            <Block title="The whole day" aside="temperature and rain, hour by hour" delay={200}>
              <DayChart hours={report.today} day={report.daily[0]} nowIso={report.current.time} unit={t} />
            </Block>
            <div className="wx__minis">
              <MiniChart title="AQI (US) by hour" hours={report.today} pick={(h) => h.us_aqi} nowIso={report.current.time} floor={0}
                value={report.air?.us_aqi != null ? round(report.air.us_aqi) : '—'} note={report.air?.category.toLowerCase()}
                color={report.air?.us_aqi != null ? aqiBand(report.air.us_aqi).color : undefined} />
              <MiniChart title="UV" hours={report.today} pick={(h) => h.uv_index} nowIso={report.current.time} floor={0}
                value={round(report.current.uv_index, 1)} note={`peak ${round(report.daily[0]?.uv_max)}`} />
              <MiniChart title="Feels like" hours={report.today} pick={(h) => h.feels_like} nowIso={report.current.time} value={`${round(report.current.feels_like)}°`} />
              <MiniChart title="Humidity" hours={report.today} pick={(h) => h.humidity} nowIso={report.current.time} value={`${round(report.current.humidity)}%`} />
            </div>
          </div>

          <aside className="wx__side" aria-label="Details">
            <Block title="Air" aside={report.air?.source ? (report.air.source.kind === 'station' ? `station · ${report.air.source.station ?? ''}${report.air.source.distance_km != null ? ` · ${report.air.source.distance_km.toFixed(0)} km` : ''}` : 'modelled for this area') : undefined} delay={260}>
              {report.air ? (
                <>
                  <div className="wx-aqi" role="img" aria-label={`US air quality index ${round(report.air.us_aqi)}, ${report.air.category}`}>
                    {AQI_BANDS.map((b) => <i key={b.label} style={{ background: b.color }} />)}
                    <b style={{ left: `${Math.min(100, ((report.air.us_aqi ?? 0) / 500) * 100)}%` }} />
                  </div>
                  {report.air.scales && report.air.scales.length > 0 && (
                    <ul className="wx-scales" aria-label="Air quality on each scale">
                      {report.air.scales.filter((sc) => sc.value !== null).map((sc) => (
                        <li key={sc.id} className={sc.id === report.air?.primary_scale ? 'is-main' : ''} style={{ ['--tile-accent' as string]: scaleColor(sc.id, sc.value as number) }}>
                          <b>{round(sc.value)}</b><span>{sc.label}</span><em>{sc.category.toLowerCase()}{sc.estimated ? ' · est.' : ''}</em>
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="wx-aqi__advice">{mainAir(report.air)?.advice || report.air.advice}</p>
                  <table className="wx-table">
                    <caption className="sr-only">Pollutants</caption>
                    <thead><tr><th scope="col">Pollutant</th><th scope="col">Level</th><th scope="col">{report.air.primary_scale === 'in' ? 'Index (IN)' : 'Index (US)'}</th></tr></thead>
                    <tbody>
                      {report.air.pollutants.map((p) => (
                        <tr key={p.key} className={p.label === report.air?.dominant ? 'is-main' : ''}>
                          <th scope="row">{p.label}{p.label === report.air?.dominant && <span className="wx-table__tag">main</span>}</th>
                          <td>{round(p.value, p.value !== null && p.value < 10 ? 1 : 0)} <span className="muted">{p.unit}</span></td>
                          <td>{report.air?.primary_scale === 'in' && p.in_aqi != null ? <span style={{ color: scaleColor('in', p.in_aqi) }}>{round(p.in_aqi)}</span>
                            : p.us_aqi != null ? <span style={{ color: aqiBand(p.us_aqi).color }}>{round(p.us_aqi)}</span> : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p className="muted wx__fine">Next 24 h (US scale): between {round(report.air.low_24h)} and {round(report.air.peak_24h)}. {report.air.source?.kind === 'station' ? 'Measured at the station named above.' : 'Modelled for this area, not a street-level sensor; add an air-quality station key under Desk → More → Connections for measured readings.'}</p>
                </>
              ) : <p className="muted">Air-quality data is not available for this place right now.</p>}
            </Block>
            <Block title="Conditions" delay={320}>
              <dl className="wx-facts">
                <div><dt>Pressure</dt><dd>{round(report.current.pressure)} {report.units.pressure}</dd></div>
                <div><dt>Visibility</dt><dd>{round(report.current.visibility_km, 1)} km</dd></div>
                <div><dt>Wind</dt><dd>{round(report.current.wind_speed)} {report.units.wind} {report.current.wind_compass} ({round(report.current.wind_direction)}°)</dd></div>
                <div><dt>Gusts</dt><dd>{round(report.current.wind_gusts)} {report.units.wind}</dd></div>
                <div><dt>Cloud</dt><dd>{round(report.current.cloud_cover)}%</dd></div>
                <div><dt>Rain now</dt><dd>{round(report.current.precipitation, 1)} {report.units.precipitation}</dd></div>
                <div><dt>Sunrise</dt><dd>{clock(report.daily[0]?.sunrise)}</dd></div>
                <div><dt>Sunset</dt><dd>{clock(report.daily[0]?.sunset)}</dd></div>
              </dl>
            </Block>
            <Block title="Seven days" aside="high · low · rain · sun" delay={380}>
              <WeekStrip days={report.daily} unit={t} />
            </Block>
            <p className="muted wx__fine">{report.source}</p>
          </aside>
        </div>
      )}
    </div>
  );
}
