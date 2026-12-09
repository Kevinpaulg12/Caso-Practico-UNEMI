"""Directrices del tratamiento: lo único con lo que el asistente puede responder una duda.

Fuentes, en orden de prioridad (ninguna la escribe la IA):

1. Lo que escribió el odontólogo para este paciente: indicaciones, dieta, receta y efectos a observar.
2. El protocolo del tratamiento, validado por el equipo clínico: cuidados diarios, síntomas
   esperables con su ventana de días y signos de alarma.
3. Las recomendaciones generales de la clínica para dudas frecuentes (alcohol, gaseosas, fumar,
   ejercicio...), por especialidad: data/general_guidance.json.

La búsqueda es local y determinista (palabras y temas compartidos); el modelo de lenguaje, si está
disponible, solo elige un fragmento de esta misma lista y el servidor comprueba que exista.
"""
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..nlp import affirmed_symptoms, extract_entities, plain
from ..treatments import active_medications, medication_text

CLINIC_PHONE = '04 270 0000'
STOPWORDS = {
    'de', 'la', 'el', 'los', 'las', 'que', 'y', 'a', 'en', 'un', 'una', 'mi', 'me', 'mis', 'te', 'tu', 'tus', 'su',
    'para', 'con', 'por', 'es', 'se', 'lo', 'al', 'del', 'como', 'cuando', 'cuanto', 'cuantas', 'cuantos', 'si', 'no',
    'puedo', 'debo', 'hago', 'hacer', 'tengo', 'esta', 'estar', 'estoy', 'normal', 'pasa', 'ahora', 'todavia', 'aun',
    'algo', 'cosas', 'cosa', 'mucho', 'poco', 'bien', 'mal', 'hoy', 'ya', 'o', 'ni', 'le', 'les', 'sus', 'eso', 'esto',
    'ese', 'esa', 'este', 'tiempo', 'dias', 'dia', 'veces', 'despues', 'antes', 'cada', 'hasta', 'desde', 'sin', 'ser',
    'seguir', 'sigo', 'ir', 'voy', 'tambien', 'muy', 'mas', 'menos', 'pueda', 'deberia', 'quiero', 'necesito',
    # «Tomar» y «beber» no dicen qué: «tomar cerveza» no es «Tomar la medicación indicada».
    'tomar', 'tomo', 'tome', 'toma', 'tomes', 'tomarme', 'beber', 'bebo', 'puede', 'podria', 'hacerlo', 'usar',
}
# Temas: preguntas y fragmentos se relacionan aunque no compartan la palabra exacta
# («¿qué puedo comer?» ↔ «Dieta blanda y fría»).
TOPICS = {
    'comida': 'comer come comas coma comida comidas comiendo alimento alimentos dieta blanda blando blandas liquidos '
              'liquida masticar mastique mastico sopa pan arroz carne fruta frutas dulce dulces '
              'fria frias frios helado helados duro duros dura duras',
    'medicacion': 'medicamento medicamentos medicina medicinas medicacion pastilla pastillas tableta tabletas capsula '
                  'capsulas dosis receta antibiotico antibioticos analgesico analgesicos olvide olvido '
                  'ibuprofeno paracetamol amoxicilina clindamicina ketorolaco naproxeno diclofenaco jarabe',
    # Dudas frecuentes que suelen responder las recomendaciones generales de la clínica.
    'alcohol': 'alcohol alcoholica alcoholicas cerveza cervezas chela chelas vino vinos licor licores trago tragos ron '
               'whisky aguardiente tequila vodka',
    'gaseosa': 'gaseosa gaseosas cola coca colas refresco refrescos soda sodas sprite fanta pepsi energizante '
               'energizantes azucarada azucaradas jugo jugos',
    'caliente': 'caliente calientes cafe cafecito aromatica infusion chocolate',
    'picante': 'picante picantes aji chile condimentada condimentado acido acida acidas acidos limon',
    'pegajoso': 'chicle chicles caramelo caramelos pegajoso pegajosos mani turron',
    'nadar': 'nadar piscina mar playa sauna',
    'manejar': 'manejar conducir carro auto moto',
    'trabajo': 'trabajar trabajo clases colegio universidad estudiar oficina',
    'higiene': 'cepillar cepillarme cepillarse cepillo cepillado cepillate lavar lavarme dientes enjuague enjuagues '
               'enjuagar enjuagarme enjuagate clorhexidina hilo interdental pasta limpiar limpieza limpiarla',
    'frio': 'hielo compresa compresas local hinchazon hinchado inflamacion',
    'sangrado': 'sangra sangrado sangre sangrando gasa morder hemorragia',
    'fumar': 'fumar fumo fume cigarro cigarrillo cigarrillos tabaco vapear vaper',
    'aparato': 'brackets bracket elasticos elastico alineador alineadores retenedor ferula protesis dentadura cera '
               'alambre arco placa',
    'actividad': 'ejercicio ejercicios deporte deportes gimnasio gym correr pesas futbol bicicleta esfuerzo agacharme',
    'succion': 'escupir escupo sorbete pitillo pajita succionar',
    'dormir': 'dormir duermo noche almohada acostarme',
}
# Síntoma contado por el paciente → tema del cuidado que conviene recordarle.
SYMPTOM_TOPICS = {
    'Sangrado': 'sangrado', 'Sangrado de encías': 'higiene', 'Inflamación': 'frio', 'Dolor': 'medicacion',
    'Llaga o úlcera': 'aparato', 'Alambre que lastima': 'aparato', 'Aparato suelto o roto': 'aparato',
    'Prótesis desajustada': 'aparato', 'Sensibilidad dental': 'higiene',
}
# Signos que en cualquier tratamiento obligan a llamar de inmediato.
URGENT = {'Dificultad para tragar o respirar'}
NORMAL_QUESTION = re.compile(r'\b(es normal|es comun|es esperable|deberia (seguir|tener|doler)|sigue siendo normal'
                             r'|por que (me|todavia|aun|sigue))\b')


def stem(word):
    """Raíz aproximada: «cepíllate» y «cepillarme» comparten «cepil»; «frías» y «fría», «fria»."""
    return word[:5] if len(word) > 5 else word.rstrip('s')


def _words(text):
    return {stem(word) for word in re.findall(r'\w+', plain(text or '')) if word not in STOPWORDS and len(word) > 2}


TOPIC_STEMS = {topic: {stem(word) for word in words.split()} for topic, words in TOPICS.items()}


def topics_of(stems):
    return {topic for topic, words in TOPIC_STEMS.items() if stems & words}


@dataclass(frozen=True)
class Fragment:
    """Una frase de las directrices, con su origen: lo que el paciente lee y lo que el modelo puede elegir."""

    text: str
    source: str  # 'doctor' | 'protocolo' | 'clinica'
    kind: str  # indicaciones, dieta, receta, efectos_a_observar, cuidado o el tema de la recomendación general

    @property
    def stems(self):
        return _words(self.text)


def sentences(text):
    return [sentence.strip(' .') for sentence in re.split(r'[\n.;]+', text or '') if len(sentence.strip()) > 3]


def doctor_text(plan):
    """Lo que el odontólogo dejó escrito para el paciente."""
    medication = '; '.join(medication_text(item) for item in active_medications(plan))
    parts = {
        'indicaciones': plan.instructions,
        'dieta': getattr(plan, 'diet_instructions', ''),
        'receta': medication,
        'efectos_a_observar': plan.side_effects,
    }
    return {key: value for key, value in parts.items() if value}


GENERAL_GUIDANCE_FILE = Path(__file__).resolve().parent.parent / 'data' / 'general_guidance.json'


@lru_cache(maxsize=1)
def _general_guidance():
    with GENERAL_GUIDANCE_FILE.open(encoding='utf-8') as source:
        return json.load(source)['recomendaciones']


def general_guidance(specialty):
    """Recomendaciones generales de la clínica que aplican a la especialidad (una por tema)."""
    found = []
    for item in _general_guidance():
        text = next((entry['texto'] for entry in item['textos']
                     if specialty in entry['especialidades'] or '*' in entry['especialidades']), None)
        if text:
            found.append(Fragment(text.strip(' .'), 'clinica', item['tema']))
    return found


def fragments(plan, general=True):
    """Todas las frases que el asistente puede citar, por prioridad: odontólogo, protocolo y clínica."""
    found = [
        Fragment(sentence, 'doctor', kind)
        for kind, text in doctor_text(plan).items()
        for sentence in sentences(text)
    ]
    protocol = plan.clinical_procedure if plan.clinical_procedure_id else None
    if protocol:
        found += [Fragment(item.strip(' .'), 'protocolo', 'cuidado') for item in protocol.care_items or [] if item.strip()]
    if general:
        found += general_guidance(plan.specialty)
    return found


def score(question_stems, question_topics, fragment):
    """Palabras compartidas pesan 2; un tema compartido pesa 2 repartido entre los temas del fragmento."""
    stems = fragment.stems
    shared_words = len(question_stems & stems)
    # Una recomendación de la clínica declara su tema en el JSON: ese es el único que cuenta.
    fragment_topics = {fragment.kind} if fragment.source == 'clinica' else topics_of(stems)
    shared_topics = len(question_topics & fragment_topics)
    topic_score = 2 * shared_topics / len(fragment_topics) if fragment_topics else 0
    return 2 * shared_words + topic_score


MIN_SCORE = 2


def best_fragments(plan, question, limit=2, topics=None):
    """Las frases que mejor responden la duda; las del odontólogo tienen prioridad sobre las del protocolo."""
    question_stems = _words(question)
    question_topics = topics_of(question_stems) | set(topics or ())
    scored = [(score(question_stems, question_topics, item), index, item) for index, item in enumerate(fragments(plan))]
    scored = [(value, index, item) for value, index, item in scored if value >= MIN_SCORE]
    if not scored:
        return []
    for source in ('doctor', 'protocolo', 'clinica'):
        candidates = sorted(((value, index, item) for value, index, item in scored if item.source == source),
                            key=lambda row: (-row[0], row[1]))
        if candidates:
            top = candidates[0][0]
            # Solo las que responden casi tan bien como la mejor: sin relleno.
            chosen = [item for value, _, item in candidates[:limit] if value >= top * 0.75]
            # Una recomendación general basta: son textos completos.
            return chosen[:1] if source == 'clinica' else chosen
    return []


def symptoms_in(question):
    return list(affirmed_symptoms(extract_entities(question)))


def symptom_guidance(plan, question):
    """«¿Es normal…?»: lo esperable según el protocolo y el día de seguimiento. Nunca dice «no es grave»."""
    protocol = plan.clinical_procedure if plan.clinical_procedure_id else None
    asked = symptoms_in(question)
    alarms = set(URGENT) | set(getattr(protocol, 'alarm_symptoms', None) or [])
    lines = []
    for category in asked:
        if category in alarms:
            lines.append(f'Eso es un signo de alarma en tu tratamiento: llama de inmediato a la clínica al {CLINIC_PHONE} '
                         'o acude a emergencias.')
            continue
        if not (NORMAL_QUESTION.search(plain(question)) and protocol):
            continue
        window = (protocol.expected_symptoms or {}).get(category)
        day = plan.postoperative_day
        name = protocol.name.lower()
        symptom = f'«{category.lower()}»'
        if window is None:
            lines.append(f'Una molestia como {symptom} no figura entre lo esperable de tu {name}. '
                         f'Cuéntaselo a tu odontólogo o llama a la clínica al {CLINIC_PHONE}.')
        elif day <= window:
            lines.append(f'En tu {name} es esperable tener {symptom} hasta el día {window} después de la intervención, '
                         f'y hoy vas por el día {day}. Debería ir disminuyendo; si aumenta, avísale a tu odontólogo.')
        else:
            lines.append(f'En tu {name} se espera tener {symptom} solo hasta el día {window}, y hoy vas por el día {day}. '
                         f'Cuéntaselo a tu odontólogo o llama a la clínica al {CLINIC_PHONE}.')
    return lines


def unknown_medication(plan, question):
    """El paciente pregunta por un medicamento que no está en su receta."""
    named = {plain(entity['text']) for entity in extract_entities(question) if entity.get('label') == 'MEDICAMENTO'}
    if not named:
        return None
    prescribed = plain(' '.join(medication_text(item) for item in active_medications(plan)))
    missing = sorted(name for name in named if name not in prescribed)
    return missing or None


def quote_line(items):
    """«Según las indicaciones de tu odontólogo: «A» y «B».» o el equivalente del protocolo."""
    if not items:
        return ''
    quoted = ' y '.join(f'«{item.text}»' for item in items)
    if items[0].source == 'doctor':
        return f'Según las indicaciones de tu odontólogo: {quoted}.'
    if items[0].source == 'clinica':
        return f'Tu odontólogo no dejó una indicación sobre eso; la recomendación general de la clínica es: {quoted}.'
    return f'Entre los cuidados de tu tratamiento está: {quoted}.'


def reminder_for(plan, symptoms):
    """Cuidado de las directrices relacionado con lo que el paciente contó (sangrado → gasa, etc.)."""
    topics = {SYMPTOM_TOPICS[item] for item in symptoms if item in SYMPTOM_TOPICS}
    if not topics:
        return None
    best = None
    for fragment in fragments(plan, general=False):
        shared = topics & topics_of(fragment.stems)
        if shared and (best is None or (fragment.source == 'doctor' and best.source != 'doctor')):
            best = fragment
    return best
