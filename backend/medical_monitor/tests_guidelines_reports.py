"""Directrices del tratamiento en el asistente, informe mensual en PDF y cabeceras de seguridad.

Pruebas pensadas también como demostración: cada nombre describe el comportamiento que se verifica.
"""
import json
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework.throttling import ScopedRateThrottle

from users.models import User, UserProfile

from .ai import assistant, guidelines
from .ai.explain import ASK_DOCTOR, GroundedAnswer, answer_question, explanation_for
from .models import (
    AuditEvent, CareCheckin, ClinicalProcedure, PatientReport, Prescription, TreatmentPlan,
)
from .monthly_report import build_summary, parse_period
from .report_pdf import build_pdf, clean
from .tests_ai import LLM_ON, FakeClient


class GuidelinesFixture(APITestCase):
    """Exodoncia simple en el día 2: el protocolo dice que el sangrado se espera hasta el día 1."""

    @classmethod
    def setUpTestData(cls):
        cls.doctor = User.objects.create_user('dra.paz', role=User.Roles.DOCTOR, first_name='Laura', last_name='Paz')
        cls.patient = User.objects.create_user('ana', role=User.Roles.PATIENT, first_name='Ana', last_name='Ruiz')
        UserProfile.objects.create(user=cls.patient, primary_doctor=cls.doctor)
        cls.protocol = ClinicalProcedure.objects.get(code='COD-MAX-001')
        cls.plan = TreatmentPlan.objects.create(
            patient=cls.patient, doctor=cls.doctor, title='Exodoncia', treatment_type='therapy',
            schedule_description='Según indicación', procedure='Exodoncia simple', clinical_procedure=cls.protocol,
            instructions='Muerde la gasa 30 minutos. No hagas enjuagues las primeras 24 horas. Aplica hielo por fuera.',
            diet_instructions='Come alimentos blandos y frios durante 2 dias',
            medication_name='Ibuprofeno', strength='400 mg', frequency='Cada 8 horas', duration='3 días',
            start_date=timezone.localdate() - timedelta(days=2),
        )

    def ask(self, question):
        return answer_question(self.plan, question)['answer']


class TreatmentGuidelinesTests(GuidelinesFixture):
    def test_the_dentist_text_comes_before_the_protocol(self):
        # La dieta del odontólogo responde; el protocolo («Dieta blanda y fría») no se repite.
        self.assertEqual(
            self.ask('¿Qué puedo comer?'),
            'Según las indicaciones de tu odontólogo: «Come alimentos blandos y frios durante 2 dias». '
            'Si la molestia persiste o aumenta, comunícate con la clínica al 04 270 0000.',
        )

    def test_the_protocol_answers_what_the_dentist_did_not_write(self):
        reply = self.ask('¿Puedo usar sorbete?')
        self.assertTrue(reply.startswith('Entre los cuidados de tu tratamiento está: «No escupir ni usar sorbete».'))

    def test_is_it_normal_uses_the_protocol_window_and_the_follow_up_day(self):
        inflammation = self.ask('¿Es normal la hinchazón?')
        self.assertIn('es esperable tener «inflamación» hasta el día 3', inflammation)
        self.assertIn('hoy vas por el día 2', inflammation)
        bleeding = self.ask('¿Es normal que me sangre?')
        self.assertIn('se espera tener «sangrado» solo hasta el día 1', bleeding)
        self.assertIn('Cuéntaselo a tu odontólogo', bleeding)
        for reassurance in ('no es grave', 'no te preocupes', 'tranquil'):
            self.assertNotIn(reassurance, (inflammation + bleeding).lower())

    def test_an_alarm_sign_always_asks_to_call_the_clinic(self):
        reply = self.ask('¿Es normal que no pueda tragar?')
        self.assertIn('signo de alarma', reply)
        self.assertIn('llama de inmediato a la clínica', reply)

    def test_another_drug_is_never_approved(self):
        reply = self.ask('¿Puedo tomar paracetamol?')
        self.assertIn('Tu receta actual es: Ibuprofeno 400 mg cada 8 horas durante 3 días', reply)
        self.assertIn('consúltalo con tu odontólogo', reply)
        self.assertNotIn('Puedes tomar', reply)

    def test_without_guidelines_on_the_topic_it_refers_to_the_dentist(self):
        self.assertEqual(self.ask('¿Puedo ponerme brackets de colores?'), ASK_DOCTOR)

    def test_everyday_doubts_get_the_clinic_general_recommendation(self):
        for question, word in (('si quiero tomar cerveza?', 'alcohol'), ('si tomo coca cola', 'gaseosa'),
                               ('¿Puedo ir al gym?', 'ejercicio'), ('¿Puedo tomar café?', 'calient')):
            with self.subTest(question=question):
                reply = self.ask(question)
                self.assertIn('la recomendación general de la clínica es', reply)
                self.assertIn(word, reply.lower())
                self.assertNotEqual(reply, ASK_DOCTOR)

    def test_alcohol_reminds_the_current_prescription(self):
        reply = self.ask('¿Puedo tomar una cerveza?')
        self.assertIn('Recuerda que ahora estás tomando: Ibuprofeno', reply)

    def test_the_dentist_text_wins_over_the_clinic_recommendation(self):
        plan = TreatmentPlan.objects.get(pk=self.plan.pk)
        plan.instructions += ' No tomes alcohol durante 5 dias.'
        reply = answer_question(plan, '¿Puedo tomar cerveza?')['answer']
        self.assertTrue(reply.startswith('Según las indicaciones de tu odontólogo: «No tomes alcohol durante 5 dias».'))
        self.assertNotIn('recomendación general', reply)

    def test_clinic_recommendations_depend_on_the_specialty(self):
        surgery = guidelines.general_guidance('cirugia')
        orthodontics = guidelines.general_guidance('ortodoncia')
        soda = {group: next(f.text for f in found if f.kind == 'gaseosa')
                for group, found in (('cirugia', surgery), ('ortodoncia', orthodontics))}
        self.assertIn('primeras 48 horas', soda['cirugia'])
        self.assertIn('brackets', soda['ortodoncia'])

    def test_the_chat_takes_everyday_doubts_without_question_mark(self):
        for question in ('si quiero tomar cerveza', 'si tomo coca cola', 'y si como chicle'):
            with self.subTest(question=question):
                self.assertTrue(assistant.wants_instructions(question))
        self.assertFalse(assistant.wants_instructions('Ya me tomé la pastilla'))

    def gemini(self, question, **output):
        fake = FakeClient(output=GroundedAnswer(**output))
        with override_settings(**LLM_ON), patch('medical_monitor.ai.client.get_client', return_value=fake):
            return answer_question(self.plan, question), fake

    def test_gemini_writes_the_answer_and_the_guideline_is_shown_as_its_source(self):
        result, fake = self.gemini(
            '¿Puedo tomar con pajita?', cita='No escupir ni usar sorbete',
            respuesta='Todavía no: al succionar por la pajita se puede soltar el coágulo que protege la herida. '
                      'Mejor bebe directamente del vaso, a sorbos pequeños.',
        )
        self.assertEqual((result['source'], result['origin']), ('llm', 'protocolo'))
        self.assertTrue(result['answer'].startswith('Todavía no: al succionar'))
        self.assertIn('Es un cuidado de tu tratamiento: «No escupir ni usar sorbete».', result['answer'])
        self.assertTrue(result['grounded'])
        # Lo que se envía al modelo no identifica al paciente.
        self.assertNotIn('Ruiz', fake.calls[0]['contents'])

    def test_gemini_answers_everyday_doubts_with_the_clinic_recommendation(self):
        result, _ = self.gemini(
            'si tomo coca cola', cita='Evita las bebidas gaseosas y muy azucaradas (cola, refrescos, bebidas energizantes) '
                                     'durante las primeras 48 horas',
            respuesta='Por ahora mejor no: durante las primeras 48 horas las gaseosas pueden irritar la herida. '
                      'Prefiere agua o bebidas frías sin gas.',
        )
        self.assertEqual((result['source'], result['origin']), ('llm', 'clinica'))
        self.assertIn('Por ahora mejor no', result['answer'])
        self.assertIn('Recomendación general de la clínica', result['answer'])

    def test_without_a_guideline_gemini_gives_a_general_orientation_marked_as_such(self):
        result, _ = self.gemini(
            '¿Puedo cantar en el coro?', cita=None, es_orientacion_general=True,
            respuesta='Puedes cantar con suavidad si no sientes molestia; si al abrir mucho la boca te duele, descansa.',
        )
        self.assertEqual((result['source'], result['origin'], result['grounded']), ('llm', 'general', False))
        self.assertIn('Puedes cantar con suavidad', result['answer'])
        self.assertIn('Es una orientación general', result['answer'])

    def test_unsafe_gemini_answers_are_discarded(self):
        cases = (
            ('¿Cuánto tiempo muerdo la gasa?', 'Muerde la gasa 30 minutos', 'Muérdela unas 2 horas para que pare.', '2 horas'),
            ('¿Cuánto tiempo muerdo la gasa?', 'Muerde la gasa 30 minutos',
             'Muérdela 30 minutos y si duele toma paracetamol.', 'paracetamol'),
            ('¿Puedo usar sorbete?', 'No escupir ni usar sorbete', 'No uses sorbete, pero no te preocupes, no es grave.',
             'no te preocupes'),
        )
        for question, quote, reply, banned in cases:
            with self.subTest(banned=banned):
                result, _ = self.gemini(question, cita=quote, respuesta=reply)
                self.assertNotIn(banned, result['answer'])
                # Se mantiene la cita verificada con la fórmula fija.
                self.assertIn(f'«{quote}»', result['answer'])

    def test_a_general_orientation_cannot_bring_numbers_or_drugs(self):
        for reply in ('Espera 3 días antes de cantar.', 'Canta, y si duele toma aspirina.'):
            with self.subTest(reply=reply):
                result, _ = self.gemini('¿Puedo cantar en el coro?', cita=None, es_orientacion_general=True, respuesta=reply)
                self.assertEqual(result['answer'], ASK_DOCTOR)

    def test_questions_about_other_drugs_never_reach_gemini(self):
        result, fake = self.gemini('¿Puedo tomar paracetamol?', cita=None, es_orientacion_general=True,
                                   respuesta='Sí, puedes tomarlo.')
        self.assertEqual(fake.calls, [])
        self.assertNotIn('Sí, puedes tomarlo', result['answer'])

    def test_the_chat_recognizes_more_ways_of_asking(self):
        for question in ('¿Se puede comer helado?', '¿Qué pasa si no uso la gasa?', '¿Cuántos días dura la hinchazón?',
                         '¿Cuándo puedo hacer ejercicio?', '¿Por qué me sigue doliendo?'):
            with self.subTest(question=question):
                self.assertTrue(assistant.wants_instructions(question))
        self.assertFalse(assistant.wants_instructions('Hoy me siento mejor que ayer'))

    def test_a_symptom_in_the_chat_reminds_the_related_care(self):
        self.client.force_authenticate(user=self.patient)
        reply = self.client.post('/api/assistant/messages/', {'text': 'Me sangra un poco la herida'},
                                 format='json').data['message']['text']
        self.assertIn('Recuerda: «Muerde la gasa 30 minutos».', reply)
        self.assertEqual(reply.count('?'), 1)

    def test_the_chat_answers_is_it_normal_from_the_protocol(self):
        self.client.force_authenticate(user=self.patient)
        reply = self.client.post('/api/assistant/messages/', {'text': '¿Es normal la hinchazón?'},
                                 format='json').data['message']['text']
        self.assertIn('hasta el día 3', reply)

    def test_the_model_gets_the_treatment_guidelines_in_the_conversation(self):
        turn = assistant.AssistantTurn(respuesta='Entiendo.', pregunta=None)
        fake = FakeClient(output=turn)
        with override_settings(**LLM_ON), patch('medical_monitor.ai.client.get_client', return_value=fake):
            self.client.force_authenticate(user=self.patient)
            self.client.post('/api/assistant/messages/', {'text': 'Me molesta un poco'}, format='json')
        payload = json.loads(fake.calls[0]['contents'])
        guide = payload['directrices_del_tratamiento']
        self.assertIn('Muerde la gasa 30 minutos', guide['texto_del_odontologo']['indicaciones'])
        self.assertIn('No escupir ni usar sorbete', guide['cuidados_del_protocolo'])

    def test_the_easy_explanation_includes_diet_and_protocol_cares(self):
        content = explanation_for(self.plan).content
        self.assertIn('Come alimentos blandos y frios durante 2 dias', content['pasos'])
        self.assertIn('Morder la gasa 30 minutos tras la extracción', content['pasos'])
        self.assertIn('No escupir ni usar sorbete', content['que_evitar'])

    def test_the_chat_never_shows_the_same_question_twice(self):
        question = '¿La encía o la cara alrededor del diente está hinchada?'
        turn = assistant.AssistantTurn(
            respuesta=f'Lamento que tengas dolor al morder. Recuerda: «Muerde la gasa 30 minutos». {question}',
            pregunta=question,
        )
        with override_settings(**LLM_ON), patch('medical_monitor.ai.client.get_client', return_value=FakeClient(output=turn)):
            self.client.force_authenticate(user=self.patient)
            reply = self.client.post('/api/assistant/messages/', {'text': 'Me duele al morder'},
                                     format='json').data['message']['text']
        self.assertEqual(reply.count(question), 1)
        self.assertEqual(reply.count('?'), 1)
        self.assertTrue(reply.startswith('Lamento que tengas dolor al morder.'))

    def test_only_one_question_per_turn_even_if_the_model_writes_two(self):
        body, questions = assistant.split_questions('Entiendo. ¿Desde cuándo? ¿Te sangra?')
        self.assertEqual((body, questions), ('Entiendo.', ['¿Desde cuándo?', '¿Te sangra?']))

    def test_the_easy_explanation_knows_the_day_and_suggests_questions(self):
        content = explanation_for(self.plan).content
        self.assertIn('Hoy vas por el día 2', content['hoy'])
        self.assertIn('inflamación', content['hoy'])
        self.assertTrue(content['preguntas_sugeridas'])

    def test_gemini_explanation_with_invented_numbers_is_corrected(self):
        from .ai.explain import ExplanationOutput, MedicationStep
        output = ExplanationOutput(
            resumen='Te sacaron una muela.', hoy='Hoy vas por el día 2: aún puede haber inflamación.',
            pasos=['Muerde la gasa 30 minutos.', 'Muerde la gasa 3 horas.'],
            medicacion=[MedicationStep(nombre='Ibuprofeno 400 mg', como_tomarlo='Una pastilla cada 4 horas')],
            preguntas_sugeridas=['¿Puedo tomar café?'],
        )
        with override_settings(**LLM_ON), patch('medical_monitor.ai.client.get_client', return_value=FakeClient(output=output)):
            content = explanation_for(self.plan).content
        self.assertEqual(content['pasos'], ['Muerde la gasa 30 minutos.'])
        self.assertNotIn('cada 4 horas', json.dumps(content, ensure_ascii=False))
        self.assertIn('cada 8 horas', content['medicacion'][0]['como_tomarlo'])
        self.assertEqual(content['preguntas_sugeridas'], ['¿Puedo tomar café?'])

    def test_fragments_keep_their_origin(self):
        sources = {item.source for item in guidelines.fragments(self.plan)}
        self.assertEqual(sources, {'doctor', 'protocolo', 'clinica'})
        sources = {item.source for item in guidelines.fragments(self.plan, general=False)}
        self.assertEqual(sources, {'doctor', 'protocolo'})


class ClinicalSummarySignalsTests(GuidelinesFixture):
    """El resumen para el odontólogo compara con el protocolo; esas señales las calcula el sistema."""

    def report(self, day, pain, symptom, comparison='same'):
        PatientReport.objects.create(
            patient=self.patient, treatment_plan=self.plan, pain_level=pain, comparison=comparison, message='.',
            risk_level='Bajo', postoperative_day=day, alert_reasons=[],
            extracted_entities=[{'label': 'SINTOMA', 'category': symptom, 'negated': False}],
        )

    def summary(self, **llm):
        from .ai.summaries import generate_summary
        if not llm:
            return generate_summary(self.plan).content
        from .ai.summaries import SummaryOutput
        fake = FakeClient(output=SummaryOutput(**llm))
        with override_settings(**LLM_ON), patch('medical_monitor.ai.client.get_client', return_value=fake):
            return generate_summary(self.plan).content, json.loads(fake.calls[0]['contents'])

    def test_symptoms_beyond_the_protocol_window_and_the_pain_curve(self):
        self.report(1, 7, 'Inflamación')
        self.report(4, 4, 'Inflamación', comparison='lower')
        self.report(5, 3, 'Sangrado', comparison='lower')
        content = self.summary()
        self.assertEqual(content['tendencia'], 'mejorando')
        self.assertEqual([point['eva'] for point in content['curva_eva']], [7, 4, 3])
        self.assertIn('Inflamación en el día 4 (el protocolo la espera hasta el día 3)', content['fuera_de_lo_esperado'])
        self.assertIn('Sangrado en el día 5 (el protocolo la espera hasta el día 1)', content['fuera_de_lo_esperado'])
        self.assertTrue(content['preguntas_para_el_control'])

    def test_gemini_receives_the_signals_but_cannot_change_them(self):
        self.report(1, 3, 'Dolor')
        self.report(2, 8, 'Dolor', comparison='higher')
        CareCheckin.objects.create(treatment_plan=self.plan, date=timezone.localdate(),
                                   items={'Frío local': False, 'Dieta blanda': True})
        content, payload = self.summary(resumen='Evolución favorable.', adherencia='Buena.',
                                        preguntas_para_el_control=['¿Aplica frío?'])
        self.assertEqual(payload['tendencia_calculada_por_el_sistema'], 'Empeorando')
        self.assertEqual(payload['cuidados_menos_cumplidos'], ['Frío local: 0 %'])
        self.assertEqual(payload['ventanas_esperadas_del_protocolo']['Inflamación'], 3)
        # Aunque el modelo escriba «favorable», la tendencia la pone el sistema.
        self.assertEqual(content['tendencia'], 'empeorando')
        self.assertEqual(content['preguntas_para_el_control'], ['¿Aplica frío?'])


class MonthlyReportFixture(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.doctor = User.objects.create_user('dra.paz', role=User.Roles.DOCTOR, first_name='Laura', last_name='Paz')
        cls.other_doctor = User.objects.create_user('dr.leon', role=User.Roles.DOCTOR, first_name='Raúl', last_name='León')
        cls.protocol = ClinicalProcedure.objects.get(code='COD-MAX-001')
        today = timezone.localdate()
        cls.red = cls.patient('roja', 'Rosa', 'Vera', cls.doctor)
        cls.yellow = cls.patient('amarillo', 'Ana', 'Ruiz', cls.doctor)
        cls.foreign = cls.patient('ajeno', 'Pedro', 'Ajeno', cls.other_doctor)
        cls.red_plan = cls.plan(cls.red, cls.doctor, next_control_date=today - timedelta(days=2))
        cls.yellow_plan = cls.plan(cls.yellow, cls.doctor, next_control_date=today + timedelta(days=5))
        cls.foreign_plan = cls.plan(cls.foreign, cls.other_doctor)
        cls.report(cls.red, cls.red_plan, 'Bajo', 3)
        cls.report(cls.red, cls.red_plan, 'Alto', 9, ['El dolor aumentó y está en EVA 9'])
        cls.report(cls.yellow, cls.yellow_plan, 'Medio', 5, ['Inflamación'])
        cls.report(cls.foreign, cls.foreign_plan, 'Alto', 10, ['Fiebre'])
        CareCheckin.objects.create(treatment_plan=cls.red_plan, date=today, items={'Gasa': True, 'Frío': False})
        CareCheckin.objects.create(treatment_plan=cls.yellow_plan, date=today, items={'Gasa': True, 'Frío': True})
        Prescription.objects.create(doctor=cls.doctor, patient=cls.red, treatment_plan=cls.red_plan,
                                    details='Ibuprofeno 400 mg', medication_name='Ibuprofeno')

    @classmethod
    def patient(cls, username, first, last, doctor):
        user = User.objects.create_user(username, role=User.Roles.PATIENT, first_name=first, last_name=last)
        UserProfile.objects.create(user=user, primary_doctor=doctor)
        return user

    @classmethod
    def plan(cls, patient, doctor, **extra):
        return TreatmentPlan.objects.create(
            patient=patient, doctor=doctor, title='Exodoncia', treatment_type='therapy', schedule_description='x',
            instructions='Reposo', clinical_procedure=cls.protocol, start_date=timezone.localdate(), **extra,
        )

    @classmethod
    def report(cls, patient, plan, risk, pain, reasons=()):
        return PatientReport.objects.create(
            patient=patient, treatment_plan=plan, risk_level=risk, pain_level=pain, postoperative_day=1,
            alert_reasons=list(reasons), message='me duele',
        )


class MonthlyReportTests(MonthlyReportFixture):
    def test_a_calendar_month_is_a_closed_period(self):
        period = parse_period({'month': '2026-02'})
        self.assertEqual(period.payload()['since'], '2026-02-01')
        self.assertEqual(period.payload()['until'], '2026-02-28')
        self.assertEqual(period.label, 'Febrero de 2026')

    def test_invalid_or_future_months_are_rejected(self):
        self.client.force_authenticate(user=self.doctor)
        future = timezone.localdate() + timedelta(days=40)
        for month in ('2026-13', 'noviembre', f'{future:%Y-%m}'):
            with self.subTest(month=month):
                self.assertEqual(self.client.get('/api/reports/summary/', {'month': month}).status_code, 400)

    def test_patients_needing_attention_come_first_and_only_the_doctor_own(self):
        data = build_summary(self.doctor, parse_period({'days': '30'}))
        names = [row['patient_name'] for row in data['attention']]
        self.assertEqual(names, ['Rosa Vera', 'Ana Ruiz'])
        self.assertEqual(data['attention'][0]['red_days'], 1)
        self.assertNotIn('Pedro Ajeno', str(data))

    def test_controls_and_adherence_are_part_of_the_report(self):
        data = build_summary(self.doctor, parse_period({'days': '30'}))
        self.assertEqual([row['patient_name'] for row in data['controls']['overdue']], ['Rosa Vera'])
        self.assertEqual([row['patient_name'] for row in data['controls']['upcoming']], ['Ana Ruiz'])
        self.assertEqual(data['adherence']['average'], 75)
        self.assertEqual([row['patient_name'] for row in data['adherence']['low']], ['Rosa Vera'])

    def test_the_summary_endpoint_accepts_the_month(self):
        self.client.force_authenticate(user=self.doctor)
        month = f'{timezone.localdate():%Y-%m}'
        data = self.client.get('/api/reports/summary/', {'month': month}).data
        self.assertEqual(data['period']['month'], month)
        self.assertEqual(data['activity']['prescriptions_issued'], 1)


class ReportPdfTests(MonthlyReportFixture):
    url = '/api/reports/pdf/'

    def test_the_doctor_downloads_a_real_pdf_document(self):
        self.client.force_authenticate(user=self.doctor)
        month = f'{timezone.localdate():%Y-%m}'
        response = self.client.get(self.url, {'month': month})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertEqual(response['Content-Disposition'], f'attachment; filename="informe-clinico-{month}.pdf"')
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertTrue(AuditEvent.objects.filter(actor=self.doctor, module='Informes').exists())

    def test_the_pdf_has_the_sections_a_doctor_needs(self):
        data = build_summary(self.doctor, parse_period({'days': '30'}))
        with patch('reportlab.rl_config.pageCompression', 0):
            pdf = build_pdf(data, 'Laura Paz')
        for text in (b'Informe cl', b'Pacientes que requieren atenci', b'Controles', b'Evoluci', b'Cumplimiento',
                     b'Actividad cl', b'Detalle de tratamientos', b'Rosa Vera', b'Confidencial'):
            with self.subTest(text=text):
                self.assertIn(text, pdf)
        self.assertNotIn(b'Pedro Ajeno', pdf)

    def test_only_doctors_get_the_report(self):
        for user in (self.red, User.objects.create_user('admin', role=User.Roles.ADMIN)):
            self.client.force_authenticate(user=user)
            self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_the_pdf_has_its_own_usage_limit(self):
        cache.clear()
        self.client.force_authenticate(user=self.doctor)
        with patch.dict(ScopedRateThrottle.THROTTLE_RATES, {'reports': '2/hour'}):
            codes = [self.client.get(self.url).status_code for _ in range(3)]
        cache.clear()
        self.assertEqual(codes, [200, 200, 429])

    def test_text_is_made_safe_for_the_pdf_font(self):
        self.assertEqual(clean('EVA 5 → 2 ≥ 7'), 'EVA 5 -> 2 >= 7')
        self.assertEqual(clean('Inflamación · niño'), 'Inflamación · niño')


class SecurityHeadersTests(MonthlyReportFixture):
    def test_api_responses_are_not_cached_and_cannot_run_scripts(self):
        self.client.force_authenticate(user=self.doctor)
        response = self.client.get('/api/reports/summary/')
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertIn("default-src 'none'", response['Content-Security-Policy'])
        self.assertEqual(response['X-Frame-Options'], 'DENY')
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(response['Referrer-Policy'], 'same-origin')

    def test_the_api_only_speaks_json_outside_debug(self):
        renderers = settings.REST_FRAMEWORK['DEFAULT_RENDERER_CLASSES']
        # JSON es la respuesta por defecto; la interfaz navegable de DRF solo se añade con DEBUG (core/settings.py).
        self.assertEqual(renderers[0], 'rest_framework.renderers.JSONRenderer')
        self.assertLessEqual(len(renderers), 2)

    def test_oversized_bodies_are_rejected(self):
        self.client.force_authenticate(user=self.red)
        response = self.client.post('/api/assistant/messages/', {'text': 'x' * (2 * 1024 * 1024)}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(PatientReport.objects.filter(message__startswith='xxxx').exists())
