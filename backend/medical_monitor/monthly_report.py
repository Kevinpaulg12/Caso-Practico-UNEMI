"""Datos del informe clínico del odontólogo: un periodo (mes calendario o últimos N días).

Lo usan la vista JSON del panel y el PDF descargable, así ambos muestran exactamente lo mismo.
Todas las consultas son agregadas o en bloque: el número de consultas no crece con los pacientes.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.utils import timezone
from django.utils.formats import date_format
from rest_framework.exceptions import ValidationError

from users.models import User, patients_of

from .doctor_report import treatment_report
from .models import AlertSettings, CareCheckin, PatientReport, TreatmentPlan
from .services import detect_symptoms

MAX_DAYS = 3650
# Ventana de los próximos controles que se listan en el informe.
UPCOMING_CONTROL_DAYS = 14
LOW_ADHERENCE = 70
MAX_ATTENTION_ROWS = 50


@dataclass(frozen=True)
class Period:
    since: datetime
    until: datetime
    days: int
    label: str
    month: str | None = None

    def payload(self):
        return {
            'since': timezone.localtime(self.since).date().isoformat(),
            'until': (timezone.localtime(self.until) - timedelta(microseconds=1)).date().isoformat(),
            'label': self.label,
            'month': self.month,
        }


def _start_of(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def parse_period(params):
    """?month=2026-11 (mes calendario) o ?days=30 (últimos N días, por defecto)."""
    month = (params.get('month') or '').strip()
    now = timezone.now()
    if month:
        try:
            first = date.fromisoformat(f'{month}-01')
        except ValueError:
            raise ValidationError({'month': 'Indica el mes como AAAA-MM.'}) from None
        if first > timezone.localdate():
            raise ValidationError({'month': 'El mes no puede estar en el futuro.'})
        following = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
        since, until = _start_of(first), min(_start_of(following), now)
        label = date_format(first, 'F \\d\\e Y').capitalize()
        return Period(since, until, (following - first).days, label, month)
    days = str(params.get('days', '30'))
    if not days.isdigit() or not 1 <= int(days) <= MAX_DAYS:
        raise ValidationError({'days': 'Indica un número de días válido.'})
    days = int(days)
    return Period(now - timedelta(days=days), now, days, f'Últimos {days} días')


def _name(user):
    return (user.get_full_name() or user.username) if user else ''


def _plan_name(plan):
    if plan is None:
        return 'Sin tratamiento'
    return plan.clinical_procedure.name if plan.clinical_procedure_id else (plan.procedure or plan.title)


def build_summary(doctor, period):
    patients = patients_of(doctor)
    reports = list(
        PatientReport.objects
        .filter(patient__in=patients, created_at__gte=period.since, created_at__lt=period.until)
        .order_by('created_at', 'id')
        # Nombres del paciente y del tratamiento en la misma consulta: la lista de atención no consulta más.
        .values('id', 'patient_id', 'treatment_plan_id', 'pain_level', 'risk_level', 'message', 'created_at',
                'postoperative_day', 'alert_reasons', 'patient__first_name', 'patient__last_name',
                'patient__username', 'treatment_plan__procedure', 'treatment_plan__title',
                'treatment_plan__clinical_procedure__name')
    )

    by_patient = defaultdict(list)
    symptoms = Counter()
    for report in reports:
        by_patient[report['patient_id']].append(report)
        symptoms.update(detect_symptoms(report['message']))

    pain_by_day = defaultdict(list)
    followups = []
    for items in by_patient.values():
        first = timezone.localtime(items[0]['created_at']).date()
        last = timezone.localtime(items[-1]['created_at']).date()
        followups.append((last - first).days + 1)
        for item in items:
            # Día postoperatorio (0 = cirugía); los reportes antiguos usan los días desde el primero.
            day = item['postoperative_day']
            if day is None:
                day = (timezone.localtime(item['created_at']).date() - first).days
            # En el seguimiento por conversación el paciente puede no haber dicho su dolor.
            if day <= 14 and item['pain_level'] is not None:
                pain_by_day[day].append(item['pain_level'])

    latest_risk = Counter(items[-1]['risk_level'] for items in by_patient.values())
    counts = Counter(report['risk_level'] for report in reports)
    return {
        'days': period.days,
        'period': period.payload(),
        'patients_monitored': len(by_patient),
        'reports_total': len(reports),
        'alerts_medium': counts['Medio'],
        'alerts_high': counts['Alto'],
        'average_followup_days': round(sum(followups) / len(followups), 1) if followups else None,
        'risk_distribution': {level: latest_risk[level] for level in ('Bajo', 'Medio', 'Alto')},
        'pain_by_day': [
            {'day': day, 'average': round(sum(values) / len(values), 1), 'reports': len(values)}
            for day, values in sorted(pain_by_day.items())
        ],
        'top_symptoms': [{'label': label, 'count': count} for label, count in symptoms.most_common(5)],
        'high_pain_threshold': AlertSettings.load().high_pain,
        # Lo que hizo el odontólogo en el periodo: tratamientos, controles, recetas y altas.
        'activity': treatment_report(doctor, period.since, period.until),
        'attention': patients_needing_attention(by_patient),
        'controls': controls_due(patients),
        'adherence': adherence(patients, period),
    }


def patients_needing_attention(by_patient):
    """Pacientes cuyo último seguimiento del periodo quedó en amarillo o rojo: primero los rojos."""
    latest = [items[-1] for items in by_patient.values() if items[-1]['risk_level'] in ('Medio', 'Alto')]
    red_days = {
        patient_id: sum(item['risk_level'] == 'Alto' for item in items) for patient_id, items in by_patient.items()
    }
    rows = [
        {
            'patient_id': item['patient_id'],
            'patient_name': (f'{item["patient__first_name"]} {item["patient__last_name"]}'.strip()
                             or item['patient__username']),
            'treatment_id': item['treatment_plan_id'],
            'procedure': (item['treatment_plan__clinical_procedure__name'] or item['treatment_plan__procedure']
                          or item['treatment_plan__title'] or 'Sin tratamiento'),
            'day': item['postoperative_day'],
            'pain_level': item['pain_level'],
            'risk_level': item['risk_level'],
            'reasons': item['alert_reasons'] or [],
            'red_days': red_days[item['patient_id']],
            'last_report': item['created_at'],
        }
        for item in latest
    ]
    rows.sort(key=lambda row: (row['risk_level'] != 'Alto', -(row['pain_level'] or 0), row['patient_name']))
    return rows[:MAX_ATTENTION_ROWS]


def controls_due(patients):
    """Controles atrasados y los de los próximos días, de los tratamientos en curso."""
    today = timezone.localdate()
    plans = (
        TreatmentPlan.objects
        .filter(patient__in=patients, is_active=True, next_control_date__isnull=False,
                next_control_date__lte=today + timedelta(days=UPCOMING_CONTROL_DAYS))
        .select_related('patient', 'clinical_procedure')
        .order_by('next_control_date')[:MAX_ATTENTION_ROWS]
    )
    rows = [
        {
            'treatment_id': plan.pk,
            'patient_name': _name(plan.patient),
            'procedure': _plan_name(plan),
            'date': plan.next_control_date,
            'days_left': (plan.next_control_date - today).days,
        }
        for plan in plans
    ]
    return {
        'overdue': [row for row in rows if row['days_left'] < 0],
        'upcoming': [row for row in rows if row['days_left'] >= 0],
        'window_days': UPCOMING_CONTROL_DAYS,
    }


def adherence(patients, period):
    """Cumplimiento de los cuidados diarios en el periodo: promedio y tratamientos por debajo del 70 %."""
    checkins = (
        CareCheckin.objects
        .filter(treatment_plan__patient__in=patients,
                date__gte=timezone.localtime(period.since).date(), date__lt=timezone.localtime(period.until).date()
                + timedelta(days=1))
        .select_related('treatment_plan__patient', 'treatment_plan__clinical_procedure')
    )
    by_plan = defaultdict(list)
    for checkin in checkins:
        by_plan[checkin.treatment_plan].append(checkin.adherence)
    if not by_plan:
        return {'average': None, 'checkins': 0, 'low': []}
    values = [value for items in by_plan.values() for value in items]
    low = sorted(
        (
            {'treatment_id': plan.pk, 'patient_name': _name(plan.patient), 'procedure': _plan_name(plan),
             'average': round(sum(items) / len(items)), 'checkins': len(items)}
            for plan, items in by_plan.items()
            if sum(items) / len(items) < LOW_ADHERENCE
        ),
        key=lambda row: row['average'],
    )
    return {'average': round(sum(values) / len(values)), 'checkins': len(values), 'low': low[:MAX_ATTENTION_ROWS]}
