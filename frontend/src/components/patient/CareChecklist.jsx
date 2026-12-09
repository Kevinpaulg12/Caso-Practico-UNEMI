import { useEffect, useState } from 'react';
import api from '../../services/api';
import { IconCheck, IconCheckCircle, IconSparkles } from '../Icons';

// Checklist diario: el paciente marca lo que cumplió; mide la adherencia al tratamiento.
const DAY_NAMES = ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb'];

const isoDate = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;

// Los últimos 7 días (de más antiguo a hoy) con el cumplimiento guardado, si lo hay.
function lastWeek(history, now) {
  const byDate = Object.fromEntries(history.map((entry) => [entry.date, entry.adherence]));
  return Array.from({ length: 7 }, (_, index) => {
    const day = new Date(now);
    day.setDate(day.getDate() - (6 - index));
    const key = isoDate(day);
    return { key, label: index === 6 ? 'hoy' : DAY_NAMES[day.getDay()], number: day.getDate(), adherence: byDate[key] ?? null };
  });
}

const dayTone = (adherence) => {
  if (adherence === null) return 'border-dashed border-slate-200 bg-white text-slate-400';
  if (adherence >= 100) return 'border-emerald-500 bg-emerald-500 text-white';
  if (adherence >= 70) return 'border-emerald-200 bg-emerald-100 text-emerald-800';
  if (adherence > 0) return 'border-amber-200 bg-amber-100 text-amber-800';
  return 'border-rose-200 bg-rose-50 text-rose-700';
};

function WeekStrip({ history, adherence, now }) {
  const week = lastWeek(history, now);
  return (
    <section aria-labelledby="cuidados-semana" className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 id="cuidados-semana" className="text-sm font-bold text-slate-900">Tus últimos 7 días</h3>
        <p className="text-xs text-slate-500">
          {adherence === null ? 'Aún sin registros esta semana' : <>Cumplimiento promedio: <strong className="text-slate-800">{adherence} %</strong></>}
        </p>
      </div>
      <ol className="mt-3 grid grid-cols-7 gap-1.5 sm:gap-2">
        {week.map((day) => (
          <li key={day.key} className="flex min-w-0 flex-col items-center gap-1">
            <span className="text-[0.65rem] font-semibold uppercase tracking-wide text-slate-400">{day.label}</span>
            <span
              className={`flex aspect-square w-full max-w-[2.75rem] items-center justify-center rounded-xl border text-xs font-bold ${dayTone(day.adherence)}`}
              title={day.adherence === null ? 'Sin registro' : `${day.adherence} % cumplido`}
            >
              {day.adherence >= 100 ? <IconCheck className="h-4 w-4" /> : day.number}
            </span>
            <span className="sr-only">{day.adherence === null ? 'sin registro' : `${day.adherence} % cumplido`}</span>
          </li>
        ))}
      </ol>
      <p className="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-[0.7rem] text-slate-500">
        <span className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm bg-emerald-500" /> Todo cumplido</span>
        <span className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm bg-amber-200" /> A medias</span>
        <span className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm border border-dashed border-slate-300" /> Sin registro</span>
      </p>
    </section>
  );
}

export default function CareChecklist({ canReport }) {
  const [state, setState] = useState({ status: 'loading', items: [], history: [], adherence: null });
  const [marks, setMarks] = useState({});
  const [saved, setSaved] = useState({});
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [now] = useState(() => new Date());

  useEffect(() => {
    api.get('/care-checkins/')
      .then(({ data }) => {
        const initial = data.today?.items ?? Object.fromEntries(data.items.map((item) => [item, false]));
        setState({ status: 'ready', items: data.items, history: data.history ?? [], adherence: data.adherence_7_days ?? null });
        setMarks(initial);
        setSaved(data.today ? initial : {});
      })
      .catch(() => setState((current) => ({ ...current, status: 'error' })));
  }, []);

  const done = state.items.filter((item) => marks[item]).length;
  const total = state.items.length;
  const percent = total ? Math.round((done / total) * 100) : 0;
  const allDone = total > 0 && done === total;
  const savedToday = Object.keys(saved).length > 0;
  const changed = state.items.some((item) => Boolean(marks[item]) !== Boolean(saved[item]));
  const saveHint = !savedToday ? 'Aún no guardas el registro de hoy.' : changed ? 'Tienes cambios sin guardar.' : 'Todo guardado.';

  const toggle = (item, checked) => {
    setMessage('');
    setMarks((current) => ({ ...current, [item]: checked }));
  };
  const toggleAll = () => {
    setMessage('');
    setMarks(Object.fromEntries(state.items.map((item) => [item, !allDone])));
  };

  const save = async (event) => {
    event.preventDefault();
    setSaving(true);
    setError('');
    setMessage('');
    try {
      const { data } = await api.post('/care-checkins/', { items: marks });
      const history = [data, ...state.history.filter((item) => item.date !== data.date)];
      setState((current) => ({ ...current, history }));
      setSaved(marks);
      setMessage(`Guardado: cumpliste el ${data.adherence} % de tus cuidados de hoy.`);
    } catch (requestError) {
      setError(requestError.response?.data?.items?.[0] || requestError.response?.data?.detail || 'No se pudo guardar. Inténtalo nuevamente.');
    } finally {
      setSaving(false);
    }
  };

  if (state.status === 'loading') {
    return (
      <div className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5" aria-busy="true">
        <p className="text-xs text-slate-500">Cargando tus cuidados...</p>
        {[0, 1, 2].map((key) => <div key={key} className="h-12 animate-pulse rounded-xl bg-slate-100" />)}
      </div>
    );
  }
  if (state.status === 'error') return <p role="alert" className="rounded-2xl border border-rose-200 bg-rose-50 p-5 text-xs text-rose-700">No se pudieron cargar tus cuidados.</p>;

  const today = now.toLocaleDateString('es-EC', { weekday: 'long', day: 'numeric', month: 'long' });

  return (
    <div className="min-w-0 space-y-4">
      <section aria-labelledby="cuidados-hoy" className="min-w-0 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
        <header className="bg-gradient-to-br from-emerald-50 via-white to-white p-4 sm:p-5">
          <p className="text-[0.7rem] font-semibold uppercase tracking-wide text-emerald-700">{today}</p>
          <h2 id="cuidados-hoy" className="mt-0.5 text-base font-bold text-slate-900">Mis cuidados de hoy</h2>
          <p className="mt-1 text-xs text-slate-500">Toca cada cuidado cuando lo hagas y guarda al final. Tu odontólogo ve cuánto cumples tus indicaciones.</p>

          {canReport && total > 0 && (
            <div className="mt-4">
              <div className="flex items-baseline justify-between gap-2 text-xs">
                <span className="font-semibold text-slate-700" aria-live="polite">{done} de {total} hechos</span>
                <span className="font-bold tabular-nums text-emerald-700">{percent} %</span>
              </div>
              <div
                role="progressbar" aria-label="Cuidados de hoy cumplidos" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}
                className="mt-1.5 h-2.5 overflow-hidden rounded-full bg-slate-100"
              >
                <div className="h-full rounded-full bg-emerald-500 transition-[width] duration-500 ease-out motion-reduce:transition-none" style={{ width: `${percent}%` }} />
              </div>
            </div>
          )}
        </header>

        {!canReport || total === 0 ? (
          <p className="m-4 rounded-xl bg-slate-50 py-6 text-center text-xs text-slate-400 sm:m-5">Tu tratamiento no tiene una lista de cuidados diarios.</p>
        ) : (
          <form onSubmit={save} className="space-y-3 border-t border-slate-100 p-4 sm:p-5">
            <div className="flex justify-end">
              <button type="button" onClick={toggleAll} className="min-h-[2.75rem] rounded-lg px-3 text-xs font-semibold text-emerald-700 hover:bg-emerald-50 sm:min-h-0 sm:py-1.5">
                {allDone ? 'Desmarcar todo' : 'Marcar todo'}
              </button>
            </div>
            <fieldset className="min-w-0 space-y-2">
              <legend className="sr-only">Cuidados del día</legend>
              {state.items.map((item) => {
                const checked = Boolean(marks[item]);
                return (
                  <label
                    key={item}
                    className={`group flex min-h-[3.25rem] cursor-pointer items-center gap-3 rounded-xl border p-3 text-sm transition focus-within:ring-2 focus-within:ring-emerald-500 focus-within:ring-offset-1 ${checked ? 'border-emerald-200 bg-emerald-50 text-emerald-900' : 'border-slate-200 text-slate-700 hover:border-emerald-200 hover:bg-slate-50'}`}
                  >
                    <input type="checkbox" checked={checked} onChange={(event) => toggle(item, event.target.checked)} className="sr-only" />
                    <span
                      aria-hidden="true"
                      className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border-2 transition ${checked ? 'scale-100 border-emerald-500 bg-emerald-500 text-white' : 'border-slate-300 bg-white text-transparent group-hover:border-emerald-400'}`}
                    >
                      <IconCheck className="h-3.5 w-3.5" />
                    </span>
                    <span className={`min-w-0 flex-1 ${checked ? 'font-medium' : ''}`}>{item}</span>
                  </label>
                );
              })}
            </fieldset>

            {allDone && (
              <p className="flex items-center gap-2 rounded-xl bg-emerald-600 px-3 py-2.5 text-xs font-semibold text-white">
                <IconSparkles className="h-4 w-4 shrink-0" /> ¡Excelente! Cumpliste todos tus cuidados de hoy.
              </p>
            )}

            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <p className={`text-xs ${savedToday && !changed ? 'text-emerald-700' : 'text-slate-500'}`}>{saveHint}</p>
              <button type="submit" disabled={saving} className="inline-flex min-h-[2.75rem] w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-3 text-sm font-bold text-white hover:bg-emerald-700 disabled:opacity-50 sm:w-auto sm:py-2.5 sm:text-xs">
                <IconCheckCircle className="h-4 w-4" /> {saving ? 'Guardando...' : 'Guardar mis cuidados de hoy'}
              </button>
            </div>
            {message && <p role="status" className="text-xs font-semibold text-emerald-700">{message}</p>}
            {error && <p role="alert" className="text-xs text-rose-600">{error}</p>}
          </form>
        )}
      </section>

      {canReport && total > 0 && <WeekStrip history={state.history} adherence={state.adherence} now={now} />}
    </div>
  );
}
