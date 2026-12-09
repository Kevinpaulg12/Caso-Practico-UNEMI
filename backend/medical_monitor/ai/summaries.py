"""Resumen clínico de la evolución para el odontólogo.

Con el modelo de lenguaje se redacta a partir de datos estructurados y anonimizados; sin él, el
sistema compone un resumen estadístico. En ambos casos queda guardado en ClinicalSummary.
"""
import json
import threading
from collections import Counter
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone
from pydantic import BaseModel, Field

from ..consultations import next_control_payload
from ..models import AIInteraction, ClinicalSummary
from ..treatments import display_clinical_data
from .anonymize import mask, plan_context
from .client import AIUnavailable, structured_call
from .prompts import summary_system

DISCLAIMER = 'Resumen de apoyo: no sustituye la valoración clínica del odontólogo.'
LEVEL_LABEL = {'Bajo': 'verde', 'Medio': 'amarillo', 'Alto': 'rojo'}


class SummaryOutput(BaseModel):
    resumen: str = Field(description='Dos a cuatro frases sobre cómo evoluciona el paciente, citando días y EVA.')
    cambios_recientes: list[str] = Field(default_factory=list)
    alertas: list[str] = Field(default_factory=list)
    adherencia: str = Field(description='Valoración breve del cumplimiento de los cuidados.')
    puntos_a_revisar: list[str] = Field(default_factory=list)
    preguntas_para_el_control: list[str] = Field(
        default_factory=list, description='Hasta 3 preguntas concretas que el odontólogo puede hacer en el próximo control.',
    )


TREND_LABEL = {'mejorando': 'Mejorando', 'estable': 'Estable', 'empeorando': 'Empeorando', 'sin_datos': 'Sin datos'}


def _symptoms_by_day(report):
    return {
        entity['category'] for entity in report.extracted_entities
        if entity.get('label') == 'SINTOMA' and not entity.get('negated')
    }


def out_of_window(plan, reports):
    """Síntomas contados después del día hasta el que el protocolo los considera esperables (verificable)."""
    protocol = plan.clinical_procedure if plan.clinical_procedure_id else None
    windows = (protocol.expected_symptoms or {}) if protocol else {}
    latest = {}
    for report in reports:
        if report.postoperative_day is None:
            continue
        for category in _symptoms_by_day(report):
            if category in windows and report.postoperative_day > windows[category]:
                latest[category] = report.postoperative_day
    return [f'{category} en el día {day} (el protocolo la espera hasta el día {windows[category]})'
            for category, day in sorted(latest.items())]


def pain_curve(reports):
    return [{'dia': report.postoperative_day, 'eva': report.pain_level}
            for report in reports if report.pain_level is not None][-10:]


def trend(reports, curve):
    """Tendencia calculada por el sistema (no por el modelo): dolor reciente y último nivel de alerta."""
    if not reports:
        return 'sin_datos'
    last = reports[-1]
    if last.risk_level == 'Alto' or last.comparison == 'higher':
        return 'empeorando'
    if len(curve) >= 2:
        recent = [point['eva'] for point in curve[-3:]]
        if recent[-1] <= recent[0] - 2 or (last.comparison == 'lower' and recent[-1] <= recent[0]):
            return 'mejorando'
        if recent[-1] >= recent[0] + 2:
            return 'empeorando'
    if last.comparison == 'lower':
        return 'mejorando'
    return 'estable'


def weakest_cares(checkins):
    """Cuidados que el paciente marcó menos en la última semana (de menor a mayor cumplimiento)."""
    done, total = Counter(), Counter()
    for checkin in checkins:
        for item, value in (checkin.items or {}).items():
            total[item] += 1
            done[item] += bool(value)
    rates = sorted((round(100 * done[item] / total[item]), item) for item in total)
    return [f'{item}: {rate} %' for rate, item in rates if rate < 70][:3]


def plan_facts(plan):
    """Datos objetivos del tratamiento: alimentan tanto el resumen local como el del modelo."""
    reports = list(plan.reports.order_by('created_at', 'id'))
    since = timezone.localdate() - timedelta(days=7)
    checkins = list(plan.checkins.filter(date__gte=since))
    symptoms = Counter(category for report in reports for category in _symptoms_by_day(report))
    curve = pain_curve(reports)
    return {
        'reports': reports,
        'adherence': round(sum(item.adherence for item in checkins) / len(checkins)) if checkins else None,
        'checkins': len(checkins),
        'next_control': next_control_payload(plan),
        'controls': list(plan.controls.order_by('date', 'id')),
        'appointment_requests': list(plan.appointment_requests.filter(status='booked', starts_at__gte=timezone.now()).order_by('starts_at')),
        'symptoms': symptoms,
        'curve': curve,
        'trend': trend(reports, curve),
        'out_of_window': out_of_window(plan, reports),
        'weakest_cares': weakest_cares(checkins),
    }


def _masked(items, plan):
    """Los datos del tratamiento pueden incluir texto libre: también se enmascaran."""
    return {item['label']: mask(item['value'], plan.patient) for item in items}


def local_summary(plan, facts):
    reports = facts['reports']
    if not reports:
        overview = 'El paciente aún no ha contado cómo se siente en este tratamiento.'
        changes = []
    else:
        last = reports[-1]
        day = last.postoperative_day if last.postoperative_day is not None else '—'
        with_pain = [report for report in reports if report.pain_level is not None]
        if with_pain:
            first_pain, last_pain = with_pain[0].pain_level, with_pain[-1].pain_level
            trend = 'disminuye' if last_pain < first_pain else 'aumenta' if last_pain > first_pain else 'se mantiene'
            pain = f'El dolor {trend} (EVA {first_pain} → {last_pain}); '
        else:
            pain = 'El paciente no ha indicado su nivel de dolor; '
        overview = (
            f'{len(reports)} día(s) con seguimiento desde el inicio. {pain}'
            f'último nivel {LEVEL_LABEL[last.risk_level]} en el día {day} de seguimiento.'
        )
        changes = [f'{category}: mencionado en {count} día(s)' for category, count in facts['symptoms'].most_common(4)]
        changes += [f'Fuera de lo esperado: {item}' for item in facts['out_of_window']]
    alerts = list(dict.fromkeys(
        reason for report in reports[-5:] if report.risk_level != 'Bajo' for reason in report.alert_reasons
    ))
    adherence = (
        f'{facts["adherence"]} % de los cuidados cumplidos en los últimos 7 días ({facts["checkins"]} registros).'
        if facts['adherence'] is not None else 'Sin registros de cuidados en los últimos 7 días.'
    )
    if facts['weakest_cares']:
        adherence += f' Menos cumplidos: {"; ".join(facts["weakest_cares"])}.'
    review = []
    if alerts:
        review.append('Valorar los motivos de alerta recientes.')
    if facts['out_of_window']:
        review.append('Valorar los síntomas que persisten más allá de lo esperado en el protocolo.')
    if facts['adherence'] is not None and facts['adherence'] < 70:
        review.append('Reforzar las indicaciones de cuidado en casa.')
    control = facts['next_control']
    if facts['appointment_requests']:
        days = (timezone.localtime(facts['appointment_requests'][0].starts_at).date() - timezone.localdate()).days
        review.append(f'El paciente reservó una cita: {"hoy" if days == 0 else f"en {days} día(s)"}.')
    if control and control['overdue']:
        review.append(f'El control está atrasado {-control["days_left"]} día(s): el paciente no ha vuelto a consulta.')
    questions = [f'¿Cómo ha evolucionado la {item.split(" en el día")[0].lower()} en los últimos días?'
                 for item in facts['out_of_window']]
    questions += [f'¿Qué le dificulta cumplir «{item.rsplit(":", 1)[0]}»?' for item in facts['weakest_cares']]
    return SummaryOutput(resumen=overview, cambios_recientes=changes, alertas=alerts,
                         adherencia=adherence, puntos_a_revisar=review, preguntas_para_el_control=questions[:3])


def llm_summary(plan, facts):
    reports = facts['reports'][-15:]
    payload = {
        'contexto_del_tratamiento': plan_context(plan),
        # Un registro por día con todo lo que el paciente contó en la conversación, ya enmascarado.
        'seguimiento_diario': [
            {
                'dia': report.postoperative_day,
                'eva': report.pain_level,
                'comparacion': report.comparison,
                'nivel_calculado_por_el_sistema': LEVEL_LABEL[report.risk_level],
                'motivos': report.alert_reasons,
                'lo_que_conto_el_paciente': mask(report.message, plan.patient)[:600],
            }
            for report in reports
        ],
        # Señales calculadas por el sistema: el modelo las redacta, no las recalcula ni las contradice.
        'tendencia_calculada_por_el_sistema': TREND_LABEL[facts['trend']],
        'curva_de_dolor_eva': facts['curve'],
        'sintomas_fuera_de_la_ventana_del_protocolo': facts['out_of_window'],
        'ventanas_esperadas_del_protocolo': (plan.clinical_procedure.expected_symptoms or {}) if plan.clinical_procedure_id else {},
        'dia_actual_de_seguimiento': plan.postoperative_day,
        'adherencia_ultimos_7_dias_pct': facts['adherence'],
        'cuidados_menos_cumplidos': facts['weakest_cares'],
        'citas_reservadas': [
            {'en_dias': (timezone.localtime(item.starts_at).date() - timezone.localdate()).days, 'motivo': mask(item.reason, plan.patient)}
            for item in facts['appointment_requests']
        ],
        # Negativo = el paciente lleva esos días de atraso; nulo = no tiene un control pendiente.
        'proximo_control_en_dias': facts['next_control']['days_left'] if facts['next_control'] else None,
        'datos_del_tratamiento': _masked(display_clinical_data(plan.clinical_procedure, plan.clinical_data), plan),
        'controles_realizados': [
            {
                'dia_del_tratamiento': (visit.date - plan.surgery_date).days,
                'datos': _masked(display_clinical_data(plan.clinical_procedure, visit.clinical_data), plan),
                'notas': mask(visit.notes, plan.patient)[:300],
            }
            for visit in facts['controls'][-5:]
        ],
        'fases': [
            {'fase': phase.name, 'estado': phase.get_status_display()} for phase in plan.phases.all()
        ],
    }
    return structured_call(
        AIInteraction.Feature.SUMMARY,
        system=summary_system(),
        user=json.dumps(payload, ensure_ascii=False, default=str),
        output_format=SummaryOutput,
        effort='medium',
        max_tokens=2000,
    )


def generate_summary(plan):
    facts = plan_facts(plan)
    try:
        output, model = llm_summary(plan, facts)
        source = 'llm'
    except AIUnavailable:
        output, model, source = local_summary(plan, facts), '', 'local'
    # Lo verificable lo pone el sistema: la tendencia, la curva de EVA y los síntomas fuera de ventana.
    content = {
        **output.model_dump(),
        'tendencia': facts['trend'],
        'curva_eva': facts['curve'],
        'fuera_de_lo_esperado': facts['out_of_window'],
        'aviso': DISCLAIMER,
    }
    return ClinicalSummary.objects.create(
        treatment_plan=plan, content=content, source=source, model=model,
        report_ids=[report.id for report in facts['reports']],
    )


def summary_payload(summary):
    if summary is None:
        return None
    return {
        'id': summary.id,
        'content': summary.content,
        'source': summary.source,
        'model': summary.model,
        'created_at': summary.created_at,
        'reports_included': len(summary.report_ids),
    }


def refresh_summary_after_alert(plan):
    """Tras una alerta roja, prepara el resumen fuera de la respuesta al paciente (RNF02)."""
    if not settings.AI_SUMMARY_ON_ALERT:
        return

    def run():
        try:
            generate_summary(plan)
        finally:
            if settings.AI_IN_BACKGROUND:
                close_old_connections()

    def start():
        if settings.AI_IN_BACKGROUND:
            threading.Thread(target=run, daemon=True).start()
        else:
            run()

    transaction.on_commit(start)

