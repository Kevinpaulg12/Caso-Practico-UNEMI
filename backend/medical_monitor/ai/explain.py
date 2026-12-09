"""Indicaciones en lenguaje sencillo y preguntas del paciente sobre ellas.

Las dudas del paciente las responde Gemini con las directrices del tratamiento (odontólogo, protocolo y
recomendaciones de la clínica) y el servidor valida su respuesta; sin Gemini, se cita el fragmento local.
La explicación se guarda y solo se regenera cuando cambian las indicaciones.
"""
import hashlib
import json
import re

from pydantic import BaseModel, Field

from ..models import AIInteraction, PlainExplanation
from ..nlp import plain
from ..treatments import active_medications, medication_text
from . import guidelines
from .anonymize import plan_context
from .client import AIUnavailable, ai_enabled, structured_call
from .prompts import explanation_system, question_system

ASK_DOCTOR = 'Esa duda no está en tus indicaciones. Consúltala con tu odontólogo o llama a la clínica al 04 270 0000.'
GENERAL_ALARMS = [
    'Sangrado que no se detiene después de 30 minutos de presión',
    'Fiebre alta o hinchazón que crece hacia el cuello o el ojo',
    'Dificultad para respirar, tragar o abrir la boca',
]


class MedicationStep(BaseModel):
    nombre: str
    como_tomarlo: str
    para_que_sirve: str | None = None


class ExplanationOutput(BaseModel):
    resumen: str = Field(description='Una o dos frases sobre de qué trata el tratamiento.')
    hoy: str | None = Field(
        default=None, description='Qué esperar hoy según el día de seguimiento y las ventanas del protocolo (1-2 frases).',
    )
    pasos: list[str] = Field(default_factory=list, description='Qué hacer, en orden y con palabras sencillas.')
    que_evitar: list[str] = Field(default_factory=list)
    medicacion: list[MedicationStep] = Field(default_factory=list)
    cuando_llamar: list[str] = Field(default_factory=list, description='Señales para llamar a la clínica.')
    preguntas_sugeridas: list[str] = Field(
        default_factory=list, description='3 o 4 dudas frecuentes que este paciente podría tener, en primera persona.',
    )


DEFAULT_QUESTIONS = ['¿Qué puedo comer?', '¿Puedo tomar café o gaseosa?', '¿Puedo hacer ejercicio?', '¿Cuándo me cepillo?']


def today_context(plan):
    """Día de seguimiento y lo que el protocolo espera para hoy: cambia cada día."""
    protocol = plan.clinical_procedure if plan.clinical_procedure_id else None
    day = plan.postoperative_day
    windows = (protocol.expected_symptoms or {}) if protocol else {}
    return {
        'dia_de_seguimiento': day,
        'sintomas_esperables_hoy': sorted(name for name, until in windows.items() if day is not None and day <= until),
        'ventanas_del_protocolo': windows,
        'sintomas_de_alarma': list(getattr(protocol, 'alarm_symptoms', None) or []),
    }


def local_today(context):
    day, expected = context['dia_de_seguimiento'], context['sintomas_esperables_hoy']
    if day is None:
        return None
    if expected:
        return (f'Hoy vas por el día {day}. Es esperable que aún notes {", ".join(item.lower() for item in expected)}; '
                'debería ir disminuyendo. Si aumenta, avísale a tu odontólogo.')
    return f'Hoy vas por el día {day}. Si notas una molestia nueva o que aumenta, cuéntaselo al asistente o a tu odontólogo.'


QUANTITY = re.compile(
    r'(\d+)\s*(mg|ml|gr|g|%|minutos?|horas?|dias?|semanas?|meses|mes|veces|pastillas?|tabletas?|capsulas?|gotas?)(?!\w)'
)


def quantities(text):
    """Cifras con su unidad («3 horas», «400 mg»): un «3» de «3 días» no autoriza «3 horas»."""
    return {(number, 'mes' if unit.startswith('mes') else unit.rstrip('s')[:4])
            for number, unit in QUANTITY.findall(plain(text or ''))}


def figures_ok(text, source_text, extra_numbers=frozenset()):
    """Todas las cifras (y cada cifra con su unidad) del texto están en la fuente."""
    numbers = set(re.findall(r'\d+', source_text)) | CLINIC_NUMBERS | set(extra_numbers)
    return (not (set(re.findall(r'\d+', text or '')) - numbers)
            and not (quantities(text) - quantities(source_text)))


def checked_explanation(output, parts, context, fallback):
    """Lo que redactó Gemini se muestra solo si sus cifras (dosis, horas, días) están en la fuente."""
    source = json.dumps([parts, context], ensure_ascii=False)
    # El día de seguimiento y las ventanas del protocolo, escritos como cifra + unidad («3 dias»).
    days = [context['dia_de_seguimiento'], *context['ventanas_del_protocolo'].values()]
    source += ' ' + ' '.join(f'{day} dias' for day in days if day is not None)

    def ok(text):
        return figures_ok(text, source)

    medication = {item.nombre: item for item in fallback.medicacion}
    return ExplanationOutput(
        resumen=output.resumen if ok(output.resumen) else fallback.resumen,
        hoy=output.hoy if output.hoy and ok(output.hoy) else fallback.hoy,
        pasos=[item for item in output.pasos if ok(item)] or fallback.pasos,
        que_evitar=[item for item in output.que_evitar if ok(item)] or fallback.que_evitar,
        # Una línea de medicación con cifras inventadas se reemplaza por la receta tal cual.
        medicacion=[item if ok(item.como_tomarlo) else medication.get(item.nombre, item.model_copy(update={'como_tomarlo': ''}))
                    for item in output.medicacion] or fallback.medicacion,
        cuando_llamar=[item for item in output.cuando_llamar if ok(item)] or fallback.cuando_llamar,
        preguntas_sugeridas=[item for item in output.preguntas_sugeridas if 3 < len(item) <= 80][:4] or DEFAULT_QUESTIONS,
    )


def source_text(plan):
    """Lo que escribió el odontólogo: es la única fuente que puede usar el modelo."""
    medication = '; '.join(medication_text(item) for item in active_medications(plan))
    protocol = plan.clinical_procedure if plan.clinical_procedure_id else None
    parts = {
        'tratamiento': plan.procedure or plan.title,
        'receta': medication,
        'indicaciones': plan.instructions,
        'dieta': plan.diet_instructions,
        'efectos_a_observar': plan.side_effects,
        'cuidados_del_protocolo': '. '.join(protocol.care_items or []) if protocol else '',
        'recomendaciones_del_sistema': plan.care_recommendations,
    }
    return {key: value for key, value in parts.items() if value}


def _hash(parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _sentences(text):
    return [sentence.strip(' .') for sentence in re.split(r'[\n.;]+', text or '') if len(sentence.strip()) > 3]


def local_explanation(plan, parts, context=None):
    instructions = _sentences(parts.get('indicaciones', ''))
    instructions += _sentences(parts.get('dieta', ''))
    # Los cuidados del protocolo completan lo que el odontólogo no escribió, sin repetirlo.
    written = {plain(item) for item in instructions}
    instructions += [item for item in _sentences(parts.get('cuidados_del_protocolo', '')) if plain(item) not in written]
    avoid = [item for item in instructions if plain(item).startswith(('no ', 'evita', 'evitar'))]
    steps = [item for item in instructions if item not in avoid]
    alarms = list(getattr(plan.clinical_procedure, 'alarm_symptoms', None) or [])
    medication = [
        MedicationStep(
            nombre=' '.join(filter(None, (item['medication_name'], item['strength']))),
            como_tomarlo=', '.join(filter(None, (item['dosage_form'], (item['frequency'] or '').lower(),
                                                 f'durante {item["duration"]}' if item['duration'] else ''))),
        )
        for item in active_medications(plan)
    ]
    return ExplanationOutput(
        resumen=f'Estas son las indicaciones de tu odontólogo para tu {(parts.get("tratamiento") or "tratamiento").lower()}.',
        hoy=local_today(context or today_context(plan)),
        pasos=steps,
        que_evitar=avoid,
        medicacion=medication,
        cuando_llamar=[f'Si notas {item.lower()}' for item in alarms] + GENERAL_ALARMS,
        preguntas_sugeridas=DEFAULT_QUESTIONS,
    )


def explanation_for(plan):
    """Devuelve la explicación vigente (la regenera si cambiaron las indicaciones)."""
    parts = source_text(plan)
    context = today_context(plan)
    # El día de seguimiento entra en la huella: la sección «Hoy» se renueva una vez al día.
    digest = _hash({**parts, '_hoy': context})
    current = PlainExplanation.objects.filter(treatment_plan=plan).first()
    if current and current.source_hash == digest and (current.source == 'llm' or not ai_enabled()):
        return current
    fallback = local_explanation(plan, parts, context)
    payload = {'contexto': plan_context(plan), 'texto_del_odontologo': parts, 'seguimiento_de_hoy': context}
    try:
        output, model = structured_call(
            AIInteraction.Feature.EXPLANATION,
            system=explanation_system(),
            user=json.dumps(payload, ensure_ascii=False),
            output_format=ExplanationOutput,
            effort='low',
            max_tokens=2000,
        )
        output, source = checked_explanation(output, parts, context, fallback), 'llm'
    except AIUnavailable:
        output, model, source = fallback, '', 'local'
    explanation, _ = PlainExplanation.objects.update_or_create(
        treatment_plan=plan,
        defaults={'source_hash': digest, 'content': output.model_dump(), 'source': source, 'model': model},
    )
    return explanation



PERSISTS = 'Si la molestia persiste o aumenta, comunícate con la clínica al 04 270 0000.'
GENERAL_NOTE = ('Es una orientación general: tu odontólogo no dejó una indicación sobre eso, así que confírmala '
                'con él en tu próximo control o llama a la clínica al 04 270 0000.')
MIN_QUOTE = 10
MAX_REPLY = 700
CLINIC_NUMBERS = {'04', '270', '0000'}
# Frases que tranquilizan o diagnostican: el asistente nunca las dice (el triaje lo hace el sistema).
UNSAFE_PHRASES = re.compile(
    r'no es grave|no te preocupes|es normal que|tranquil|no pasa nada|diagnostic|te receto|te recomiendo tomar'
    r'|aumenta la dosis|deja de tomar|suspende'
)
SOURCE_NOTES = {
    'doctor': 'Lo indicó tu odontólogo',
    'protocolo': 'Es un cuidado de tu tratamiento',
    'clinica': 'Recomendación general de la clínica',
}


class GroundedAnswer(BaseModel):
    cita: str | None = Field(
        default=None, description='Fragmento copiado literalmente de las directrices que responde la duda, o null.',
    )
    respuesta: str | None = Field(
        default=None,
        description='Respuesta cálida y clara a la duda, en 2 a 4 frases, basada en la cita (o, sin cita, una '
                    'orientación general de cuidado bucal sin medicamentos, dosis ni plazos). Null si no puedes responder.',
    )
    es_orientacion_general: bool = Field(
        default=False, description='true si la respuesta no se basa en ninguna directriz (cita=null).',
    )


def quoted_fragment(items, quote):
    """El fragmento de las directrices que contiene la cita; None si no está (la IA inventó)."""
    wanted = ' '.join(plain(quote or '').split()).strip(' .«»"')
    if len(wanted) < MIN_QUOTE:
        return None
    return next((item for item in items if wanted in ' '.join(plain(item.text).split())), None)


def quoted_sentence(parts, quote):
    """Compatibilidad: la frase del texto del odontólogo que contiene la cita."""
    items = [guidelines.Fragment(sentence, 'doctor', kind) for kind, text in parts.items() for sentence in _sentences(text)]
    found = quoted_fragment(items, quote)
    return found.text if found else None


def safe_reply(plan, text, source_text):
    """La respuesta redactada por Gemini se muestra solo si pasa los controles del servidor.

    Se descarta si es demasiado larga, si trae cifras (dosis, horas, días) que no están en la directriz citada,
    si nombra un medicamento que no está en la receta o si tranquiliza, diagnostica o cambia la medicación.
    """
    text = ' '.join((text or '').split())
    if not text or len(text) > MAX_REPLY:
        return None
    if not figures_ok(text, source_text):
        return None
    if UNSAFE_PHRASES.search(plain(text)) or guidelines.unknown_medication(plan, text):
        return None
    return text


def compose(plan, question, chosen, reply=None):
    """Arma la respuesta en el servidor: alarmas y ventanas del protocolo, luego la respuesta y su fuente.

    reply es lo que redactó Gemini (ya validado); sin él se usa la cita con la fórmula fija.
    """
    lines = guidelines.symptom_guidance(plan, question)
    missing = guidelines.unknown_medication(plan, question)
    prescribed = [medication_text(item) for item in active_medications(plan)]
    if missing and prescribed and not any(item.kind == 'receta' for item in chosen):
        lines.append(f'Tu receta actual es: {"; ".join(prescribed)}. Antes de tomar otro medicamento '
                     f'({", ".join(missing)}), consúltalo con tu odontólogo.')
    if chosen:
        if reply:
            lines.append(reply)
            lines.append(f'{SOURCE_NOTES[chosen[0].source]}: «{chosen[0].text}».')
        else:
            lines.append(guidelines.quote_line(chosen))
        # Con alcohol de por medio, se le recuerda lo que está tomando.
        if prescribed and any(item.kind == 'alcohol' for item in chosen):
            lines.append(f'Recuerda que ahora estás tomando: {"; ".join(prescribed)}.')
        lines.append(PERSISTS)
    elif reply:
        lines += [reply, GENERAL_NOTE]
    if not lines:
        return ASK_DOCTOR
    return ' '.join(lines)


def answer_question(plan, question):
    """Responde una duda solo con las directrices del tratamiento; nunca con recomendaciones propias.

    Se usa primero lo que escribió el odontólogo y, si no lo cubre, los cuidados del protocolo validado
    por la clínica. Las preguntas «¿es normal…?» se responden con la ventana de días del protocolo.
    Gemini elige el fragmento y redacta una respuesta natural basada en él; el servidor comprueba que el
    fragmento exista y que la respuesta no traiga cifras, medicamentos ni tranquilizaciones inventadas.
    Si ninguna directriz cubre la duda, Gemini puede dar una orientación general, que se presenta como tal.
    Sin Gemini (o si su respuesta no pasa los controles), responde la búsqueda local con la cita.
    """
    items = guidelines.fragments(plan)
    source, model, reply = 'local', '', None
    general = False
    chosen = []
    # Con un medicamento que no está en la receta no se busca un fragmento parecido: se deriva.
    asks_other_drug = guidelines.unknown_medication(plan, question)
    if items and not asks_other_drug:
        try:
            output, model = structured_call(
                AIInteraction.Feature.QUESTION,
                system=question_system(),
                user=json.dumps({
                    'tratamiento': plan_context(plan)['tratamiento'],
                    'texto_del_odontologo': guidelines.doctor_text(plan),
                    'cuidados_del_protocolo': [item.text for item in items if item.source == 'protocolo'],
                    'recomendaciones_generales_de_la_clinica': [item.text for item in items if item.source == 'clinica'],
                    'pregunta_del_paciente': question,
                }, ensure_ascii=False),
                output_format=GroundedAnswer,
                effort='low',
                max_tokens=800,
            )
            source = 'llm'
            found = quoted_fragment(items, output.cita) if output.cita else None
            if found:
                chosen = [found]
                # Solo las cifras de la directriz citada: un «2» de la dieta no vale para la gasa.
                reply = safe_reply(plan, output.respuesta, found.text)
            else:
                # La cita no está en las directrices (o el modelo no eligió ninguna): primero la búsqueda local,
                # que también conoce las recomendaciones generales de la clínica.
                chosen = guidelines.best_fragments(plan, question)
                if chosen or output.cita:
                    source = 'local'
                elif output.es_orientacion_general:
                    # Sin directriz: la orientación general de Gemini, sin ninguna cifra propia.
                    reply = safe_reply(plan, output.respuesta, '')
                    general = reply is not None
        except AIUnavailable:
            chosen = guidelines.best_fragments(plan, question)
    answer = compose(plan, question, chosen, reply)
    quote = chosen[0].text if chosen else None
    origin = chosen[0].source if chosen else ('general' if general else None)
    return {
        'answer': answer, 'grounded': answer != ASK_DOCTOR and not general, 'quote': quote,
        'origin': origin, 'source': source, 'model': model,
    }


def explanation_payload(explanation):
    return {'content': explanation.content, 'source': explanation.source, 'model': explanation.model,
            'updated_at': explanation.updated_at}
