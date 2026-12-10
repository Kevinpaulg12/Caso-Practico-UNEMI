import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import api from '../../services/api';
import { IconArrowRight, IconBell, IconCalendar, IconCheckCircle } from '../Icons';
import { patientSectionPath } from '../patientSections';

const BACKGROUND = { headers: { 'X-Background-Request': '1' } };
const SEEN_KEY = 'ds-patient-notifications-seen';
const REFRESH_MS = 5 * 60000;
// La invitación diaria a conversar no se muestra como aviso: el asistente ya está a un clic en el menú.
const HIDDEN_KINDS = new Set(['report']);
// Cada aviso lleva a la pantalla donde se atiende.
const ACTIONS = {
  care: { section: 'cuidados', label: 'Ver mis cuidados' },
  control: { section: 'tratamiento', label: 'Ver mi tratamiento' },
};

function readSeen() {
  try {
    const value = JSON.parse(localStorage.getItem(SEEN_KEY));
    return Array.isArray(value) ? value : [];
  } catch {
    return [];
  }
}

function writeSeen(keys) {
  try {
    localStorage.setItem(SEEN_KEY, JSON.stringify(keys));
  } catch {
    // Sin almacenamiento local, el contador simplemente se reinicia.
  }
}

/**
 * Campana del paciente junto a su perfil: recordatorios vigentes del tratamiento (próximo control y
 * cuidados del día). El número cuenta los que aún no ha visto.
 */
export default function PatientNotifications() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState([]);
  const [seen, setSeen] = useState(readSeen);
  const [marker, setMarker] = useState(seen);
  const containerRef = useRef(null);

  const load = useCallback(() => {
    api.get('/reminders/', BACKGROUND)
      .then(({ data }) => setItems(Array.isArray(data) ? data.filter((item) => !HIDDEN_KINDS.has(item.kind)) : []))
      .catch(() => {});
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    const close = (event) => {
      if (!containerRef.current?.contains(event.target)) setOpen(false);
    };
    const closeWithEscape = (event) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', closeWithEscape);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', closeWithEscape);
    };
  }, []);

  const unseen = items.filter((item) => !seen.includes(item.key)).length;

  // Al abrir, lo pendiente se marca como visto (el número desaparece), pero los puntos azules siguen
  // señalando lo nuevo hasta que se cierre.
  const toggle = () => {
    if (!open) {
      const keys = items.map((item) => item.key);
      setMarker(seen);
      setSeen(keys);
      writeSeen(keys);
    }
    setOpen(!open);
  };

  const goTo = (section) => {
    setOpen(false);
    navigate(patientSectionPath(section));
  };

  return (
    <div ref={containerRef} className="relative z-50">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="true"
        aria-label={unseen ? `Notificaciones (${unseen} nuevas)` : 'Notificaciones'}
        onClick={toggle}
        className={`relative flex h-10 w-10 items-center justify-center rounded-full transition-colors active:scale-95 ${open ? 'bg-slate-100 text-slate-900' : 'text-slate-500 hover:bg-slate-100 hover:text-slate-900'}`}
      >
        <IconBell className={`h-5 w-5 ${unseen ? 'origin-top motion-safe:animate-[bell-ring_1.2s_ease-in-out_1]' : ''}`} />
        {unseen > 0 && (
          <span aria-hidden="true" className="absolute right-1 top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-600 px-1 text-[9px] font-black text-white ring-2 ring-white">
            {unseen > 9 ? '9+' : unseen}
          </span>
        )}
      </button>

      {open && (
        <div role="dialog" aria-label="Notificaciones" className="ds-pop absolute right-0 mt-2 w-[min(22rem,calc(100vw-2rem))] origin-top-right overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl ring-1 ring-black/5">
          <header className="border-b border-slate-100 px-4 py-3">
            <strong className="text-sm font-bold text-slate-900">Notificaciones</strong>
          </header>
          <div className="max-h-[min(28rem,70vh)] overflow-y-auto">
            {!items.length ? (
              <p className="px-4 py-8 text-center text-xs text-slate-500">
                <IconBell className="mx-auto mb-2 h-6 w-6 text-slate-300" />
                No tienes recordatorios pendientes.
              </p>
            ) : (
              <ul aria-label="Recordatorios" className="divide-y divide-slate-100">
                {items.map((item) => {
                  const care = item.kind === 'care';
                  const Icon = care ? IconCheckCircle : IconCalendar;
                  const action = ACTIONS[item.kind];
                  const content = (
                    <>
                      <span className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${care ? 'bg-emerald-100 text-emerald-700' : 'bg-blue-100 text-blue-700'}`}>
                        <Icon className="h-3.5 w-3.5" />
                      </span>
                      <span className="min-w-0 flex-1 text-xs text-slate-700">
                        {item.text}
                        {action && (
                          <span className="mt-1.5 flex items-center gap-1 text-[11px] font-bold text-blue-700 group-hover:underline">
                            {action.label}<IconArrowRight className="h-3 w-3" />
                          </span>
                        )}
                      </span>
                      {!marker.includes(item.key) && <span aria-label="Nueva" className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-blue-600" />}
                    </>
                  );
                  return (
                    <li key={item.key}>
                      {action ? (
                        // Toda la notificación es pulsable y lleva a su pantalla.
                        <button type="button" onClick={() => goTo(action.section)} className="group flex w-full gap-3 px-4 py-3 text-left hover:bg-slate-50 focus-visible:bg-slate-50 focus-visible:outline-none">
                          {content}
                        </button>
                      ) : (
                        <div className="flex gap-3 px-4 py-3">{content}</div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
