import { Suspense, lazy, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import DoctorLayout from '../components/DoctorLayout';
import ChartLoading from '../components/charts/ChartLoading';
import api from '../services/api';
import { IconAlertTriangle, IconCalendar, IconDownload, IconFileText } from '../components/Icons';

// D3 se descarga solo al abrir el informe.
const PainByDayChart = lazy(() => import('../components/charts/ReportCharts').then((module) => ({ default: module.PainByDayChart })));
const SymptomChart = lazy(() => import('../components/charts/ReportCharts').then((module) => ({ default: module.SymptomChart })));

const RISK_LABELS = { Bajo: 'Evolución normal', Medio: 'En observación', Alto: 'Riesgo alto' };
const RISK_COLORS = { Bajo: 'text-emerald-700', Medio: 'text-amber-700', Alto: 'text-rose-700' };
const RISK_BADGES = { Alto: 'bg-rose-50 text-rose-700 border-rose-200', Medio: 'bg-amber-50 text-amber-800 border-amber-200' };
const PERIODS = { month: 'Mes calendario', 30: 'Últimos 30 días', 90: 'Últimos 90 días', 365: 'Último año' };

function currentMonth() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}

function saveFile(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Se libera después: algunos navegadores todavía leen el enlace tras el clic.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function percent(value, total) {
  return total ? `${((value / total) * 100).toFixed(1)}%` : '0%';
}

const longDate = (value) => (value ? new Date(`${String(value).slice(0, 10)}T00:00:00`).toLocaleDateString('es-EC', { day: 'numeric', month: 'short', year: 'numeric' }) : '—');

function downloadCsv(report, slug) {
  const activity = report.activity;
  const rows = [
    ['Indicador', 'Valor'],
    ['Periodo', report.period?.label ?? `${report.days} días`],
    ...(activity ? [
      ['Tratamientos iniciados', activity.treatments_started],
      ['Tratamientos en curso', activity.treatments_active],
      ['Tratamientos con alta', activity.treatments_discharged],
      ['Pacientes atendidos', activity.patients_treated],
      ['Controles realizados', activity.controls_given],
      ['Altas dadas', activity.discharges_given],
      ['Recetas emitidas', activity.prescriptions_issued],
      ['Citas atendidas', activity.appointments_attended],
      ['Citas canceladas', activity.appointments_cancelled],
      ...activity.by_procedure.map((item) => [`Tratamientos: ${item.procedure}`, item.total]),
      ...activity.top_medications.map((item) => [`Recetado: ${item.name}`, item.count]),
    ] : []),
    ['Pacientes monitoreados', report.patients_monitored],
    ['Reportes', report.reports_total],
    ['Reportes de riesgo medio', report.alerts_medium],
    ['Reportes de riesgo alto', report.alerts_high],
    ['Seguimiento promedio (días)', report.average_followup_days ?? ''],
    ...report.pain_by_day.map((item) => [`EVA promedio día ${item.day}`, item.average]),
    ...report.top_symptoms.map((item) => [`Síntoma: ${item.label}`, item.count]),
    ...(activity?.treatments.length ? [
      [],
      ['Paciente', 'Tratamiento', 'Piezas', 'Inicio', 'Estado', 'Controles', 'Medicación', 'Alertas rojas'],
      ...activity.treatments.map((item) => [
        item.patient_name, item.procedure, item.teeth.join(' '), item.start_date ?? '', item.status,
        item.controls, item.medications.join(', '), item.high_alerts,
      ]),
    ] : []),
  ];
  const csv = rows.map((row) => row.map((cell) => `"${String(cell).replaceAll('"', '""')}"`).join(',')).join('\n');
  saveFile(new Blob([`﻿${csv}`], { type: 'text/csv;charset=utf-8' }), `informe-clinico-${slug}.csv`);
}

export default function Reports() {
  const [period, setPeriod] = useState('month');
  const [month, setMonth] = useState(currentMonth);
  const [report, setReport] = useState(null);
  const [error, setError] = useState('');
  const [downloading, setDownloading] = useState(false);
  const params = period === 'month' ? { month } : { days: period };
  const slug = period === 'month' ? month : `ultimos-${period}-dias`;

  useEffect(() => {
    let stale = false;
    api.get('/reports/summary/', { params: period === 'month' ? { month } : { days: period } })
      .then(({ data }) => {
        if (stale) return;
        setReport(data);
        setError('');
      })
      .catch(() => {
        if (!stale) setError('No se pudo cargar el informe.');
      });
    return () => {
      stale = true;
    };
  }, [period, month]);

  // El PDF lo arma el servidor: un documento A4 con lo que necesita el odontólogo, no una captura.
  const downloadPdf = async () => {
    setDownloading(true);
    setError('');
    try {
      const { data } = await api.get('/reports/pdf/', { params, responseType: 'blob' });
      saveFile(new Blob([data], { type: 'application/pdf' }), `informe-clinico-${slug}.pdf`);
    } catch (requestError) {
      setError(requestError.response?.status === 429
        ? 'Generaste muchos informes en poco tiempo. Vuelve a intentarlo en unos minutos.'
        : 'No se pudo generar el PDF. Vuelve a intentarlo.');
    } finally {
      setDownloading(false);
    }
  };

  const latestTotal = report ? Object.values(report.risk_distribution).reduce((sum, value) => sum + value, 0) : 0;
  const activity = report?.activity;

  return (
    <DoctorLayout
      title="Informes clínicos"
      subtitle="Los tratamientos que realizaste y cómo evolucionaron tus pacientes. Descárgalo en PDF para tu revisión mensual."
    >
      <div className="mb-6 flex flex-col gap-2.5 sm:flex-row sm:flex-wrap sm:items-end sm:justify-between">
        <div className="flex flex-wrap items-end gap-2.5">
          <label className="grid gap-1 text-[11px] font-semibold text-slate-600">
            Periodo
            <select
              value={period}
              onChange={(event) => setPeriod(event.target.value)}
              className="min-h-[2.5rem] rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 shadow-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
            >
              {Object.entries(PERIODS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          {period === 'month' && (
            <label className="grid gap-1 text-[11px] font-semibold text-slate-600">
              Mes
              <input
                type="month"
                value={month}
                max={currentMonth()}
                onChange={(event) => event.target.value && setMonth(event.target.value)}
                className="min-h-[2.5rem] rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 shadow-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
              />
            </label>
          )}
        </div>
        <div className="grid grid-cols-2 gap-2 sm:flex">
          <button
            type="button"
            onClick={() => downloadCsv(report, slug)}
            disabled={!report}
            className="inline-flex min-h-[2.5rem] items-center justify-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-bold text-slate-700 shadow-sm transition hover:bg-slate-50 disabled:opacity-50"
          >
            <IconDownload className="h-4 w-4" />Exportar CSV
          </button>
          <button
            type="button"
            onClick={downloadPdf}
            disabled={!report || downloading}
            aria-busy={downloading || undefined}
            className="inline-flex min-h-[2.5rem] items-center justify-center gap-1.5 rounded-xl bg-blue-600 px-3.5 py-2 text-xs font-bold text-white shadow-sm transition hover:bg-blue-700 active:scale-[0.98] disabled:opacity-50"
          >
            <IconFileText className="h-4 w-4" />{downloading ? 'Generando PDF...' : 'Descargar PDF'}
          </button>
        </div>
      </div>

      {error && <p role="alert" className="mb-4 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-700">{error}</p>}

      {report && (
        <>
          <p className="mb-5 text-xs text-slate-500">
            {report.period?.label ?? `Últimos ${report.days} días`}
            {report.period && ` · del ${longDate(report.period.since)} al ${longDate(report.period.until)}`}
            {activity?.doctor_name && ` · Dr(a). ${activity.doctor_name}`}
          </p>

          <Attention rows={report.attention ?? []} controls={report.controls} />

          {activity && <Activity activity={activity} />}

          <h2 className="mb-3 mt-8 text-xs font-black uppercase tracking-wider text-slate-500 print:break-before-auto">Evolución de tus pacientes</h2>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <Metric title="Pacientes monitoreados" value={report.patients_monitored} detail={`${report.reports_total} reportes`} />
            <Metric title="Reportes en observación" value={report.alerts_medium} detail={percent(report.alerts_medium, report.reports_total)} />
            <Metric title="Reportes de riesgo alto" value={report.alerts_high} detail={percent(report.alerts_high, report.reports_total)} />
            <Metric title="Seguimiento promedio" value={report.average_followup_days === null ? '—' : `${report.average_followup_days} días`} detail="Del primer al último reporte" />
          </div>

          <section className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6 print:break-inside-avoid print:shadow-none">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <h2 className="text-sm font-bold text-slate-900">Dolor promedio (EVA) por día de seguimiento</h2>
              <span className="rounded-full bg-rose-50 border border-rose-200 px-2.5 py-1 text-[10px] font-bold text-rose-700">
                Riesgo alto: EVA ≥ {report.high_pain_threshold}
              </span>
            </div>
            {report.pain_by_day.length === 0 ? (
              <p className="mt-4 rounded-xl bg-slate-50 p-6 text-center text-xs text-slate-500">No hay reportes en este periodo.</p>
            ) : (
              <Suspense fallback={<ChartLoading />}>
                <PainByDayChart data={report.pain_by_day} threshold={report.high_pain_threshold} />
              </Suspense>
            )}
          </section>

          <div className="mt-6 grid gap-6 lg:grid-cols-2">
            <section className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6 print:break-inside-avoid print:shadow-none">
              <h2 className="text-sm font-bold text-slate-900">Riesgo actual por paciente</h2>
              <div className="mt-4 space-y-1.5 text-xs">
                {Object.entries(report.risk_distribution).map(([level, value]) => (
                  <p key={level} className="flex justify-between text-slate-700">
                    <span>{RISK_LABELS[level]}</span>
                    <strong className={RISK_COLORS[level]}>{value} ({percent(value, latestTotal)})</strong>
                  </p>
                ))}
              </div>
            </section>

            <section className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6 print:break-inside-avoid print:shadow-none">
              <h2 className="text-sm font-bold text-slate-900">Signos de alarma mencionados</h2>
              {report.top_symptoms.length === 0 ? (
                <p className="mt-4 text-xs text-slate-500">Ningún reporte menciona signos de alarma.</p>
              ) : (
                <Suspense fallback={<ChartLoading />}>
                  <SymptomChart data={report.top_symptoms} />
                </Suspense>
              )}
            </section>
          </div>
        </>
      )}
    </DoctorLayout>
  );
}

// Lo que pide una acción va primero: pacientes en amarillo o rojo y controles atrasados.
function Attention({ rows, controls }) {
  const overdue = controls?.overdue ?? [];
  const upcoming = controls?.upcoming ?? [];
  if (!rows.length && !overdue.length && !upcoming.length) return null;
  return (
    <div className="mb-8 grid gap-6 lg:grid-cols-[1.5fr_1fr]">
      <section aria-labelledby="requieren-atencion" className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6">
        <h2 id="requieren-atencion" className="flex items-center gap-2 text-sm font-bold text-slate-900">
          <IconAlertTriangle className="h-4 w-4 text-rose-600" />Pacientes que requieren atención
        </h2>
        <p className="text-xs text-slate-500">Su último seguimiento del periodo quedó en amarillo o rojo.</p>
        {rows.length === 0 ? (
          <p className="mt-4 rounded-xl bg-slate-50 p-4 text-center text-xs text-slate-500">Ningún paciente terminó el periodo en amarillo o rojo.</p>
        ) : (
          <ul className="mt-3 divide-y divide-slate-100">
            {rows.map((row) => (
              <li key={row.patient_id} className="grid gap-1.5 py-3 sm:grid-cols-[1fr_auto] sm:items-start sm:gap-4">
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-2">
                    {row.treatment_id ? (
                      <Link to={`/panel-doctor/tratamientos/${row.treatment_id}`} className="text-sm font-semibold text-slate-900 hover:text-blue-700 hover:underline">{row.patient_name}</Link>
                    ) : <span className="text-sm font-semibold text-slate-900">{row.patient_name}</span>}
                    <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${RISK_BADGES[row.risk_level]}`}>{RISK_LABELS[row.risk_level]}</span>
                  </p>
                  <p className="text-xs text-slate-600">
                    {row.procedure}{row.day !== null && ` · día ${row.day}`}{row.pain_level !== null && ` · EVA ${row.pain_level}/10`}
                  </p>
                  {row.reasons.length > 0 && <p className="mt-1 text-xs text-slate-500">{row.reasons.join('; ')}</p>}
                </div>
                <p className="text-[11px] text-slate-500 sm:text-right">{longDate(row.last_report)}</p>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="controles" className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6">
        <h2 id="controles" className="flex items-center gap-2 text-sm font-bold text-slate-900">
          <IconCalendar className="h-4 w-4 text-blue-600" />Controles
        </h2>
        <p className="text-xs text-slate-500">Atrasados y los de los próximos {controls?.window_days ?? 14} días.</p>
        {overdue.length + upcoming.length === 0 ? (
          <p className="mt-4 rounded-xl bg-slate-50 p-4 text-center text-xs text-slate-500">No hay controles pendientes.</p>
        ) : (
          <ul className="mt-3 divide-y divide-slate-100 text-xs">
            {[...overdue, ...upcoming].map((row) => (
              <li key={row.treatment_id} className="flex items-start justify-between gap-3 py-2.5">
                <span className="min-w-0">
                  <Link to={`/panel-doctor/tratamientos/${row.treatment_id}`} className="block truncate font-semibold text-slate-900 hover:text-blue-700 hover:underline">{row.patient_name}</Link>
                  <span className="block truncate text-slate-500">{row.procedure}</span>
                </span>
                <span className={`shrink-0 text-right ${row.days_left < 0 ? 'font-bold text-rose-700' : 'text-slate-600'}`}>
                  {row.days_left < 0 ? `Atrasado ${-row.days_left} d` : row.days_left === 0 ? 'Hoy' : longDate(row.date)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function Activity({ activity }) {
  const stats = [
    ['Tratamientos iniciados', activity.treatments_started, `${activity.treatments_active} en curso · ${activity.treatments_discharged} con alta`],
    ['Pacientes atendidos', activity.patients_treated, `${activity.reports_received} reportes recibidos`],
    ['Controles realizados', activity.controls_given, `${activity.appointments_attended} citas atendidas`],
    ['Altas dadas', activity.discharges_given, `${activity.treatments_with_high_alerts} tratamientos con alerta roja`],
    ['Recetas emitidas', activity.prescriptions_issued, `${activity.top_medications.length} medicamentos distintos`],
    ['Citas canceladas', activity.appointments_cancelled, 'Por ti o por el paciente'],
  ];
  const topCount = activity.top_medications[0]?.count ?? 0;

  return (
    <>
      <h2 className="mb-3 text-xs font-black uppercase tracking-wider text-slate-500">Tu actividad clínica</h2>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 print:grid-cols-3">
        {stats.map(([title, value, detail]) => <Metric key={title} title={title} value={value} detail={detail} />)}
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[1.4fr_1fr] print:grid-cols-[1.4fr_1fr]">
        <section aria-labelledby="por-procedimiento" className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6 print:break-inside-avoid print:shadow-none">
          <h2 id="por-procedimiento" className="text-sm font-bold text-slate-900">Tratamientos por procedimiento</h2>
          {activity.by_procedure.length === 0 ? (
            <p className="mt-4 text-xs text-slate-500">No iniciaste tratamientos en este periodo.</p>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="text-[10px] uppercase tracking-wide text-slate-400">
                  <tr><th className="py-2 pr-3 font-bold">Procedimiento</th><th className="py-2 pr-3 text-right font-bold">Total</th><th className="py-2 pr-3 text-right font-bold">En curso</th><th className="py-2 pr-3 text-right font-bold">Alta</th><th className="py-2 text-right font-bold">Pacientes</th></tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {activity.by_procedure.map((item) => (
                    <tr key={item.procedure}>
                      <td className="py-2 pr-3"><strong className="block text-slate-900">{item.procedure}</strong><span className="text-[10px] text-slate-500">{item.specialty}</span></td>
                      <td className="py-2 pr-3 text-right font-black tabular-nums text-slate-900">{item.total}</td>
                      <td className="py-2 pr-3 text-right tabular-nums text-slate-600">{item.active}</td>
                      <td className="py-2 pr-3 text-right tabular-nums text-slate-600">{item.discharged}</td>
                      <td className="py-2 text-right tabular-nums text-slate-600">{item.patients}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section aria-labelledby="mas-recetados" className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6 print:break-inside-avoid print:shadow-none">
          <h2 id="mas-recetados" className="text-sm font-bold text-slate-900">Medicamentos más recetados</h2>
          {activity.top_medications.length === 0 ? (
            <p className="mt-4 text-xs text-slate-500">No emitiste recetas en este periodo.</p>
          ) : (
            <ul className="mt-3 space-y-2.5 text-xs">
              {activity.top_medications.map((item) => (
                <li key={item.name}>
                  <span className="flex justify-between gap-2"><span className="truncate text-slate-800">{item.name}</span><strong className="tabular-nums text-slate-900">{item.count}</strong></span>
                  <span className="mt-1 block h-1.5 overflow-hidden rounded-full bg-slate-100">
                    <span className="block h-full rounded-full bg-blue-600 print:bg-slate-700" style={{ width: `${Math.round((item.count / topCount) * 100)}%` }} />
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <section aria-labelledby="detalle-tratamientos" className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6 print:shadow-none">
        <h2 id="detalle-tratamientos" className="text-sm font-bold text-slate-900">Detalle de tratamientos</h2>
        <p className="text-xs text-slate-500">Cada tratamiento que iniciaste en el periodo, con sus controles, medicación y alertas.</p>
        {activity.treatments.length === 0 ? (
          <p className="mt-4 rounded-xl bg-slate-50 p-6 text-center text-xs text-slate-500">Sin tratamientos en este periodo.</p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-xs">
              <thead className="text-[10px] uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="py-2 pr-3 font-bold">Paciente</th><th className="py-2 pr-3 font-bold">Tratamiento</th><th className="py-2 pr-3 font-bold">Inicio</th>
                  <th className="py-2 pr-3 font-bold">Estado</th><th className="py-2 pr-3 text-right font-bold">Controles</th><th className="py-2 pr-3 font-bold">Medicación</th><th className="py-2 text-right font-bold">Alertas</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {activity.treatments.map((item) => (
                  <tr key={item.id} className="align-top print:break-inside-avoid">
                    <td className="py-2 pr-3 font-semibold text-slate-900">
                      <Link to={`/panel-doctor/tratamientos/${item.id}`} className="hover:text-blue-700 hover:underline print:no-underline">{item.patient_name}</Link>
                    </td>
                    <td className="py-2 pr-3 text-slate-700">{item.procedure}{item.teeth.length > 0 && <span className="block text-[10px] text-slate-400">Piezas {item.teeth.join(', ')}</span>}</td>
                    <td className="py-2 pr-3 whitespace-nowrap text-slate-600">{longDate(item.start_date)}</td>
                    <td className="py-2 pr-3">
                      <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${item.status === 'Alta' ? 'bg-slate-100 text-slate-600' : 'bg-emerald-50 text-emerald-700'}`}>
                        {item.status}{item.discharged_at ? ` · ${longDate(item.discharged_at)}` : ''}
                      </span>
                    </td>
                    <td className="py-2 pr-3 text-right tabular-nums text-slate-700">{item.controls}</td>
                    <td className="py-2 pr-3 text-slate-600">{item.medications.join(', ') || '—'}</td>
                    <td className={`py-2 text-right tabular-nums ${item.high_alerts ? 'font-bold text-rose-700' : 'text-slate-400'}`}>{item.high_alerts}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

function Metric({ title, value, detail }) {
  return (
    <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm print:break-inside-avoid print:p-3 print:shadow-none">
      <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{title}</p>
      <p className="mt-2 text-2xl font-black text-slate-900">{value}</p>
      <p className="mt-1 text-xs text-slate-500">{detail}</p>
    </article>
  );
}
