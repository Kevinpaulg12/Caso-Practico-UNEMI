"""Informe clínico del odontólogo en PDF, generado en el servidor con ReportLab.

No es una captura de la pantalla: es un documento A4 pensado para leerse impreso. El orden sigue la
prioridad clínica: primero lo que pide una acción (pacientes en alerta, controles atrasados), después
la evolución del periodo y al final la actividad y el detalle de tratamientos.
"""
from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from django.utils import timezone
from django.utils.formats import date_format
from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    CondPageBreak, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

# Paleta: tinta azul profunda para el texto, el azul de la marca solo como acento, y los tres colores
# del semáforo clínico, siempre acompañados de texto (no se depende solo del color al imprimir en gris).
INK = colors.HexColor('#0F2A3D')
BRAND = colors.HexColor('#1D5FD1')
MUTED = colors.HexColor('#5B6B7B')
RULE = colors.HexColor('#D5DDE5')
WASH = colors.HexColor('#F3F6F9')
RED = colors.HexColor('#B42318')
AMBER = colors.HexColor('#B54708')
GREEN = colors.HexColor('#067647')
RISK = {'Alto': ('Rojo', RED), 'Medio': ('Amarillo', AMBER), 'Bajo': ('Verde', GREEN)}

PAGE_W, PAGE_H = A4
MARGIN = 16 * mm
CONTENT_W = PAGE_W - 2 * MARGIN

STYLES = {
    'title': ParagraphStyle('title', fontName='Helvetica-Bold', fontSize=19, leading=23, textColor=INK),
    'subtitle': ParagraphStyle('subtitle', fontName='Helvetica', fontSize=10, leading=14, textColor=MUTED),
    'h2': ParagraphStyle('h2', fontName='Helvetica-Bold', fontSize=12.5, leading=16, textColor=INK,
                         spaceBefore=12, spaceAfter=3),
    'lead': ParagraphStyle('lead', fontName='Helvetica', fontSize=9, leading=12.5, textColor=MUTED, spaceAfter=6),
    'body': ParagraphStyle('body', fontName='Helvetica', fontSize=9.5, leading=13.5, textColor=INK),
    'cell': ParagraphStyle('cell', fontName='Helvetica', fontSize=8.2, leading=10.4, textColor=INK),
    'cell_muted': ParagraphStyle('cell_muted', fontName='Helvetica', fontSize=7.4, leading=9.4, textColor=MUTED),
    'cell_right': ParagraphStyle('cell_right', fontName='Helvetica', fontSize=8.2, leading=10.4, textColor=INK,
                                 alignment=TA_RIGHT),
    'head': ParagraphStyle('head', fontName='Helvetica-Bold', fontSize=7.4, leading=9.4, textColor=MUTED),
    'head_right': ParagraphStyle('head_right', fontName='Helvetica-Bold', fontSize=7.4, leading=9.4, textColor=MUTED,
                                 alignment=TA_RIGHT),
    'kpi_value': ParagraphStyle('kpi_value', fontName='Helvetica-Bold', fontSize=17, leading=20, textColor=INK),
    'kpi_label': ParagraphStyle('kpi_label', fontName='Helvetica', fontSize=7.8, leading=10, textColor=MUTED),
    'empty': ParagraphStyle('empty', fontName='Helvetica-Oblique', fontSize=8.8, leading=12, textColor=MUTED),
    'late': ParagraphStyle('late', fontName='Helvetica-Bold', fontSize=8.2, leading=10.4, textColor=RED),
}

# Helvetica usa WinAnsi: los signos que no existen ahí se sustituyen para que no salgan como cajas.
REPLACEMENTS = {'→': '->', '≥': '>=', '≤': '<=', '–': '-', '—': '-', '…': '...', '•': '-'}


def clean(value):
    text = '' if value is None else str(value)
    for old, new in REPLACEMENTS.items():
        text = text.replace(old, new)
    return text.encode('cp1252', 'replace').decode('cp1252')


def p(value, style='cell'):
    return Paragraph(escape(clean(value)), STYLES[style])


def long_date(value):
    if not value:
        return '-'
    if hasattr(value, 'hour'):
        value = timezone.localtime(value).date()
    return date_format(value, 'j M Y')


class NumberedCanvas(canvas.Canvas):
    """Pie con «Página N de M»: se guardan las páginas y se numeran al final."""

    def __init__(self, *args, footer='', **kwargs):
        super().__init__(*args, **kwargs)
        self._pages = []
        self._footer = footer

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self._draw_footer(total)
            super().showPage()
        super().save()

    def _draw_footer(self, total):
        self.setStrokeColor(RULE)
        self.setLineWidth(0.6)
        self.line(MARGIN, 12 * mm, PAGE_W - MARGIN, 12 * mm)
        self.setFont('Helvetica', 7.2)
        self.setFillColor(MUTED)
        self.drawString(MARGIN, 8 * mm, clean(self._footer))
        self.drawRightString(PAGE_W - MARGIN, 8 * mm, f'Página {self._pageNumber} de {total}')


def table(rows, widths, header=True, zebra=True):
    """Tabla con la cabecera repetida en cada página."""
    result = Table(rows, colWidths=widths, repeatRows=1 if header else 0, hAlign='LEFT')
    style = [
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 3.2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3.2),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('LINEBELOW', (0, 0), (-1, -1), 0.4, RULE),
    ]
    if header:
        style += [('LINEBELOW', (0, 0), (-1, 0), 0.9, INK), ('BOTTOMPADDING', (0, 0), (-1, 0), 4)]
    if zebra:
        style += [('ROWBACKGROUNDS', (0, 1 if header else 0), (-1, -1), [colors.white, WASH])]
    result.setStyle(TableStyle(style))
    return result


def section(title, lead=None):
    parts = [CondPageBreak(40 * mm), p(title, 'h2')]
    if lead:
        parts.append(p(lead, 'lead'))
    return parts


def empty(text):
    return p(text, 'empty')


# --- Bloques del informe ----------------------------------------------------------------------------

def header(doctor_name, period, generated):
    left = [p('DentalSense', 'subtitle'), p('Informe clínico mensual', 'title'),
            p(f'Dr(a). {doctor_name}', 'subtitle')]
    right = [
        p('Periodo', 'cell_muted'), p(period['label'], 'body'),
        p(f'{long_date(_date(period["since"]))} al {long_date(_date(period["until"]))}', 'cell_muted'),
        Spacer(0, 3), p('Generado', 'cell_muted'), p(date_format(generated, 'j M Y, H:i'), 'cell'),
    ]
    block = Table([[left, right]], colWidths=[CONTENT_W * 0.64, CONTENT_W * 0.36])
    block.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('LINEBELOW', (0, 0), (-1, -1), 2, BRAND),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
    ]))
    return [block, Spacer(0, 8)]


def _date(value):
    return date.fromisoformat(value) if isinstance(value, str) else value


def narrative(report):
    """Un párrafo que el odontólogo puede leer en diez segundos antes de mirar las tablas."""
    activity = report.get('activity') or {}
    red = sum(1 for row in report['attention'] if row['risk_level'] == 'Alto')
    yellow = sum(1 for row in report['attention'] if row['risk_level'] == 'Medio')
    overdue = len(report['controls']['overdue'])
    sentences = [
        f'En este periodo iniciaste {activity.get("treatments_started", 0)} tratamiento(s) en '
        f'{activity.get("patients_treated", 0)} paciente(s), realizaste {activity.get("controls_given", 0)} '
        f'control(es) y diste {activity.get("discharges_given", 0)} alta(s).',
        f'{report["patients_monitored"]} paciente(s) contaron cómo se sentían ({report["reports_total"]} día(s) de '
        'seguimiento).',
    ]
    if red or yellow:
        sentences.append(f'Al cierre, {red} paciente(s) quedaron en rojo y {yellow} en amarillo: se listan primero.')
    else:
        sentences.append('Ningún paciente terminó el periodo en amarillo o rojo.')
    if overdue:
        sentences.append(f'Hay {overdue} control(es) atrasado(s).')
    if report['adherence']['average'] is not None:
        sentences.append(f'El cumplimiento promedio de los cuidados fue del {report["adherence"]["average"]} %.')
    return [p(' '.join(sentences), 'body'), Spacer(0, 8)]


def kpis(report):
    activity = report.get('activity') or {}
    cells = [
        (activity.get('treatments_started', 0), 'Tratamientos iniciados'),
        (activity.get('patients_treated', 0), 'Pacientes atendidos'),
        (activity.get('controls_given', 0), 'Controles realizados'),
        (activity.get('discharges_given', 0), 'Altas dadas'),
        (report['patients_monitored'], 'Pacientes con seguimiento'),
        (report['alerts_high'], 'Días en rojo'),
        (activity.get('prescriptions_issued', 0), 'Recetas emitidas'),
        (activity.get('appointments_attended', 0), 'Citas atendidas'),
    ]
    rows = [[[p(value, 'kpi_value'), p(label, 'kpi_label')] for value, label in cells[start:start + 4]]
            for start in (0, 4)]
    grid = Table(rows, colWidths=[CONTENT_W / 4] * 4)
    grid.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.6, RULE), ('INNERGRID', (0, 0), (-1, -1), 0.6, RULE),
        ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
    ]))
    return [grid]


def risk_cell(level):
    label, color = RISK.get(level, ('-', MUTED))
    style = ParagraphStyle('risk', parent=STYLES['cell'], fontName='Helvetica-Bold', textColor=color)
    return Paragraph(label, style)


def attention(report):
    rows = report['attention']
    parts = section('Pacientes que requieren atención',
                    'Último seguimiento del periodo en amarillo o rojo. El nivel lo calcula el motor de reglas '
                    'clínicas; los motivos son los que detectó en lo que contó el paciente.')
    if not rows:
        return parts + [empty('Ningún paciente terminó el periodo en amarillo o rojo.')]
    data = [[p('Paciente', 'head'), p('Tratamiento', 'head'), p('Día', 'head_right'), p('EVA', 'head_right'),
             p('Nivel', 'head'), p('Motivos', 'head'), p('Último reporte', 'head')]]
    for row in rows:
        data.append([
            [p(row['patient_name']), p(f'{row["red_days"]} día(s) en rojo', 'cell_muted')],
            p(row['procedure']),
            p('-' if row['day'] is None else row['day'], 'cell_right'),
            p('-' if row['pain_level'] is None else f'{row["pain_level"]}/10', 'cell_right'),
            risk_cell(row['risk_level']),
            p('; '.join(row['reasons']) or '-'),
            p(long_date(row['last_report'])),
        ])
    widths = [0.19, 0.17, 0.06, 0.08, 0.09, 0.27, 0.14]
    return parts + [table(data, [CONTENT_W * w for w in widths])]


def controls(report):
    due = report['controls']
    parts = section('Controles', f'Atrasados y los de los próximos {due["window_days"]} días, de tratamientos en curso.')
    rows = due['overdue'] + due['upcoming']
    if not rows:
        return parts + [empty('No hay controles atrasados ni próximos.')]
    data = [[p('Paciente', 'head'), p('Tratamiento', 'head'), p('Fecha', 'head'), p('Estado', 'head')]]
    for row in rows:
        late = row['days_left'] < 0
        state = (f'Atrasado {-row["days_left"]} día(s)' if late
                 else 'Hoy' if row['days_left'] == 0 else f'En {row["days_left"]} día(s)')
        data.append([p(row['patient_name']), p(row['procedure']), p(long_date(row['date'])),
                     p(state, 'late' if late else 'cell')])
    return parts + [table(data, [CONTENT_W * w for w in (0.3, 0.34, 0.16, 0.2)])]


def pain_chart(report):
    """Barras del EVA promedio por día de seguimiento, con la línea del umbral de riesgo alto."""
    points = report['pain_by_day']
    width, height = CONTENT_W, 150
    left, bottom, top = 26, 24, 12
    plot_w, plot_h = width - left - 6, height - bottom - top
    drawing = Drawing(width, height)
    for level in (0, 2, 4, 6, 8, 10):
        y = bottom + plot_h * level / 10
        drawing.add(Line(left, y, left + plot_w, y, strokeColor=RULE, strokeWidth=0.5))
        drawing.add(String(left - 5, y - 2.5, str(level), fontName='Helvetica', fontSize=6.5, fillColor=MUTED,
                           textAnchor='end'))
    threshold = report['high_pain_threshold']
    slot = plot_w / max(len(points), 1)
    bar = min(22, slot * 0.62)
    for index, item in enumerate(points):
        x = left + slot * index + (slot - bar) / 2
        h = plot_h * item['average'] / 10
        color = RED if item['average'] >= threshold else BRAND
        drawing.add(Rect(x, bottom, bar, h, fillColor=color, strokeColor=None))
        drawing.add(String(x + bar / 2, bottom + h + 2.5, f'{item["average"]:g}', fontName='Helvetica-Bold',
                           fontSize=6.5, fillColor=INK, textAnchor='middle'))
        drawing.add(String(x + bar / 2, bottom - 9, f'D{item["day"]}', fontName='Helvetica', fontSize=6.5,
                           fillColor=MUTED, textAnchor='middle'))
    y = bottom + plot_h * threshold / 10
    drawing.add(Line(left, y, left + plot_w, y, strokeColor=RED, strokeWidth=0.8, strokeDashArray=[3, 2]))
    drawing.add(String(left + plot_w, y + 3, f'Riesgo alto: EVA >= {threshold}', fontName='Helvetica',
                       fontSize=6.5, fillColor=RED, textAnchor='end'))
    drawing.add(String(left, 2, 'Día de seguimiento (0 = día de la intervención)', fontName='Helvetica',
                       fontSize=6.5, fillColor=MUTED))
    return drawing


def evolution(report):
    heading = section('Evolución del dolor',
                      'EVA promedio por día de seguimiento (primeros 14 días), con todos los pacientes del periodo.')
    # El título no queda solo al pie de una página: va junto con su gráfico.
    body = [pain_chart(report)] if report['pain_by_day'] else [empty('No hay registros de dolor en este periodo.')]
    parts = [heading[0], KeepTogether(heading[1:] + body)]
    distribution = report['risk_distribution']
    total = sum(distribution.values())
    rows = [[p('Nivel al cierre', 'head'), p('Pacientes', 'head_right'), p('%', 'head_right')]]
    for level in ('Alto', 'Medio', 'Bajo'):
        value = distribution.get(level, 0)
        rows.append([risk_cell(level), p(value, 'cell_right'),
                     p(f'{(100 * value / total):.0f} %' if total else '-', 'cell_right')])
    symptoms = [[p('Signo de alarma mencionado', 'head'), p('Días', 'head_right')]]
    symptoms += [[p(item['label']), p(item['count'], 'cell_right')] for item in report['top_symptoms']]
    if len(symptoms) == 1:
        symptoms.append([empty('Ninguno en este periodo.'), p('')])
    half = CONTENT_W / 2 - 6
    pair = Table([[table(rows, [half * 0.5, half * 0.25, half * 0.25]),
                   table(symptoms, [half * 0.75, half * 0.25])]],
                 colWidths=[CONTENT_W / 2, CONTENT_W / 2])
    pair.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                              ('RIGHTPADDING', (0, 0), (-1, -1), 6)]))
    return parts + [Spacer(0, 6), pair]


def adherence(report):
    data = report['adherence']
    parts = section('Cumplimiento de los cuidados',
                    'Del checklist diario del paciente. Se listan los tratamientos por debajo del 70 %.')
    if data['average'] is None:
        return parts + [empty('Los pacientes no registraron cuidados en este periodo.')]
    parts.append(p(f'Promedio del periodo: {data["average"]} % en {data["checkins"]} registro(s).', 'body'))
    if not data['low']:
        return parts + [Spacer(0, 3), empty('Ningún tratamiento quedó por debajo del 70 %.')]
    rows = [[p('Paciente', 'head'), p('Tratamiento', 'head'), p('Cumplimiento', 'head_right'), p('Registros', 'head_right')]]
    rows += [[p(row['patient_name']), p(row['procedure']), p(f'{row["average"]} %', 'cell_right'),
              p(row['checkins'], 'cell_right')] for row in data['low']]
    return parts + [Spacer(0, 4), table(rows, [CONTENT_W * w for w in (0.32, 0.38, 0.15, 0.15)])]


def activity(report):
    data = report.get('activity')
    if not data:
        return []
    parts = section('Actividad clínica', 'Tratamientos que iniciaste en el periodo, por procedimiento, y lo que más recetaste.')
    procedures = [[p('Procedimiento', 'head'), p('Total', 'head_right'), p('Activos', 'head_right'),
                   p('Alta', 'head_right'), p('Pac.', 'head_right')]]
    procedures += [[[p(row['procedure']), p(row['specialty'], 'cell_muted')], p(row['total'], 'cell_right'),
                    p(row['active'], 'cell_right'), p(row['discharged'], 'cell_right'), p(row['patients'], 'cell_right')]
                   for row in data['by_procedure']]
    if len(procedures) == 1:
        procedures.append([empty('Sin tratamientos iniciados.'), '', '', '', ''])
    medications = [[p('Medicamento', 'head'), p('Recetas', 'head_right')]]
    medications += [[p(row['name']), p(row['count'], 'cell_right')] for row in data['top_medications']]
    if len(medications) == 1:
        medications.append([empty('Sin recetas.'), ''])
    wide, narrow = CONTENT_W * 0.6 - 6, CONTENT_W * 0.4 - 6
    pair = Table([[table(procedures, [wide * w for w in (0.44, 0.13, 0.15, 0.13, 0.15)]),
                   table(medications, [narrow * 0.75, narrow * 0.25])]],
                 colWidths=[CONTENT_W * 0.6, CONTENT_W * 0.4])
    pair.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                              ('RIGHTPADDING', (0, 0), (-1, -1), 6)]))
    return parts + [pair]


def treatments(report):
    data = report.get('activity')
    if not data:
        return []
    parts = section('Detalle de tratamientos', 'Cada tratamiento iniciado en el periodo, con sus controles, medicación y alertas.')
    if not data['treatments']:
        return parts + [empty('Sin tratamientos en este periodo.')]
    rows = [[p('Paciente', 'head'), p('Tratamiento', 'head'), p('Inicio', 'head'), p('Estado', 'head'),
             p('Controles', 'head_right'), p('Medicación', 'head'), p('Días en rojo', 'head_right')]]
    for item in data['treatments']:
        status = item['status'] + (f' ({long_date(item["discharged_at"])})' if item['discharged_at'] else '')
        procedure = [p(item['procedure'])]
        if item['teeth']:
            procedure.append(p(f'Piezas {", ".join(str(tooth) for tooth in item["teeth"])}', 'cell_muted'))
        rows.append([
            p(item['patient_name']), procedure, p(long_date(item['start_date'])), p(status),
            p(item['controls'], 'cell_right'), p(', '.join(item['medications']) or '-'),
            p(item['high_alerts'], 'cell_right'),
        ])
    widths = [0.18, 0.2, 0.11, 0.14, 0.09, 0.19, 0.09]
    return parts + [table(rows, [CONTENT_W * w for w in widths])]


def build_pdf(report, doctor_name):
    """Devuelve los bytes del PDF del informe."""
    buffer = BytesIO()
    generated = timezone.localtime()
    period = report['period']
    footer = (f'DentalSense - Informe de Dr(a). {doctor_name} - {period["label"]} - '
              'Confidencial: contiene datos de salud (LOPDP).')
    document = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=14 * mm, bottomMargin=18 * mm,
        title=clean(f'Informe clínico - {period["label"]}'), author=clean(f'Dr(a). {doctor_name}'),
        subject='Informe clínico mensual', creator='DentalSense',
    )
    story = [
        *header(doctor_name, period, generated),
        *narrative(report),
        *kpis(report),
        *attention(report),
        *controls(report),
        *evolution(report),
        *adherence(report),
        *activity(report),
        *treatments(report),
        Spacer(0, 14),
        p('Informe generado automáticamente a partir de las consultas, controles, recetas y del seguimiento diario '
          'registrado en DentalSense. Es un apoyo para la revisión clínica: no reemplaza la historia clínica ni la '
          'valoración del odontólogo.', 'cell_muted'),
    ]
    document.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, footer=footer, **kwargs))
    return buffer.getvalue()
