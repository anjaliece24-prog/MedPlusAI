
import json
import mimetypes
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from io import BytesIO
from xml.sax.saxutils import escape

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from google.genai import types

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from .models import (
    PatientProfile,
    DoctorProfile,
    MedicalRecord,
    ExtractedReport,
)

from .ai_views import client


ALLOWED_EXTENSIONS = {'.pdf', '.jpg', '.jpeg', '.png'}
MAX_FILE_SIZE = 10 * 1024 * 1024

ALLOWED_MIME_TYPES = {
    'application/pdf',
    'image/jpeg',
    'image/png',
}


# --------------------------------------------------
# PATIENT: UPLOAD MEDICAL RECORD
# --------------------------------------------------

@login_required
def upload_medical_record(request):

    patient = PatientProfile.objects.filter(
        user=request.user
    ).first()

    if not patient:
        return redirect('home')

    if request.method == 'POST':

        title = request.POST.get('title', '').strip()
        record_type = request.POST.get('record_type', '')
        description = request.POST.get('description', '').strip()
        uploaded_file = request.FILES.get('document')

        valid_types = dict(MedicalRecord.RECORD_TYPES)

        if not title or not record_type or not uploaded_file:
            messages.error(request, 'Please complete all required fields.')

        elif record_type not in valid_types:
            messages.error(request, 'Please select a valid record type.')

        elif Path(uploaded_file.name).suffix.lower() not in ALLOWED_EXTENSIONS:
            messages.error(
                request,
                'Only PDF, JPG, JPEG and PNG files are allowed.'
            )

        elif uploaded_file.size > MAX_FILE_SIZE:
            messages.error(request, 'File size must not exceed 10 MB.')

        else:
            MedicalRecord.objects.create(
                patient=patient,
                title=title,
                record_type=record_type,
                document=uploaded_file,
                description=description
            )

            messages.success(
                request,
                'Medical record uploaded successfully!'
            )

            return redirect('patient_medical_records')

    return render(
        request,
        'healthcare/upload_medical_record.html'
    )


# --------------------------------------------------
# PATIENT: VIEW MEDICAL RECORDS
# --------------------------------------------------

@login_required
def patient_medical_records(request):

    patient = PatientProfile.objects.filter(
        user=request.user
    ).first()

    if not patient:
        return redirect('home')

    records = MedicalRecord.objects.filter(
        patient=patient
    ).order_by('-uploaded_at')

    return render(
        request,
        'healthcare/patient_medical_records.html',
        {'records': records}
    )


# --------------------------------------------------
# DOCTOR: VIEW PATIENT MEDICAL RECORDS
# --------------------------------------------------

@login_required
def doctor_medical_records(request):

    doctor = DoctorProfile.objects.filter(
        user=request.user
    ).first()

    if not doctor:
        return redirect('home')

    records = MedicalRecord.objects.filter(
        patient__appointments__doctor=doctor
    ).select_related(
        'patient__user'
    ).distinct().order_by('-uploaded_at')

    return render(
        request,
        'healthcare/doctor_medical_records.html',
        {'records': records}
    )


# --------------------------------------------------
# PATIENT / AUTHORIZED DOCTOR: DOWNLOAD DOCUMENT
# --------------------------------------------------

@login_required
def download_medical_record(request, record_id):

    record = get_object_or_404(
        MedicalRecord,
        id=record_id
    )

    is_patient = PatientProfile.objects.filter(
        user=request.user,
        id=record.patient_id
    ).exists()

    is_authorized_doctor = DoctorProfile.objects.filter(
        user=request.user,
        appointments__patient=record.patient
    ).exists()

    if not (is_patient or is_authorized_doctor):
        raise Http404

    if not record.document:
        raise Http404

    try:
        file_handle = record.document.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404

    return FileResponse(
        file_handle,
        as_attachment=True,
        filename=Path(record.document.name).name
    )


# --------------------------------------------------
# PATIENT: ANALYZE REPORT OR PRESCRIPTION USING GEMINI
# --------------------------------------------------

@login_required
@require_POST
def analyze_medical_report(request, record_id):

    patient = PatientProfile.objects.filter(
        user=request.user
    ).first()

    if not patient:
        raise Http404

    record = get_object_or_404(
        MedicalRecord,
        id=record_id,
        patient=patient,
        record_type__in=['Report', 'Lab Report', 'Prescription']
    )

    if not record.document:
        messages.error(request, 'The uploaded document is unavailable.')
        return redirect('patient_medical_records')

    if not client:
        messages.error(request, 'Gemini is not configured. Please try later.')
        return redirect('patient_medical_records')

    extension = Path(record.document.name).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        messages.error(request, 'Unsupported document format.')
        return redirect('patient_medical_records')

    report = None

    try:
        record.document.open('rb')
        file_bytes = record.document.read()
        record.document.close()

        if not file_bytes:
            raise ValueError('The uploaded document is empty.')

        if len(file_bytes) > MAX_FILE_SIZE:
            raise ValueError('The document exceeds the 10 MB limit.')

        mime_type, _ = mimetypes.guess_type(record.document.name)

        if mime_type not in ALLOWED_MIME_TYPES:
            raise ValueError('Unsupported document content type.')

        report, created = ExtractedReport.objects.get_or_create(
            medical_record=record
        )

        report.status = 'Processing'
        report.error_message = ''
        report.save()

        # Different extraction instructions for each document type.
        if record.record_type == 'Prescription':

            prompt = """
You are MediPlusAI, a prescription information extraction assistant.

Carefully read the attached prescription.

Extract only medicine information that is clearly visible in the
uploaded document.

Return ONLY valid JSON in this exact structure:

{
  "tests": [
    {
      "medicine_name": "Medicine name",
      "strength": "Medicine strength or Not specified",
      "dosage": "Dosage as written or Not specified",
      "frequency": "Frequency as written or Not specified",
      "duration": "Duration as written or Not specified",
      "instructions": "Instructions as written or Not specified",
      "explanation": "A simple description of the extracted medicine information"
    }
  ],
  "summary": "A short summary of the prescription information extracted."
}

Important rules:

1. Extract only information visible in the prescription.
2. Do not invent medicine names, strengths, dosages or instructions.
3. Preserve the medicine names and instructions as printed.
4. If a field is missing or unclear, write Not specified.
5. Do not guess unreadable handwriting.
6. Do not recommend additional medicines.
7. Do not change or suggest changes to dosage or frequency.
8. Do not provide a diagnosis or treatment recommendation.
9. Do not decide whether a prescription is medically appropriate.
10. If the document is not a prescription or cannot be read,
    return an empty tests list and explain the issue in summary.
11. Explain that extracted information must be confirmed with
    the prescribing doctor or pharmacist.
"""

        else:

            prompt = """
You are MediPlusAI, a medical report information assistant.

Carefully read the attached laboratory report.

Extract the laboratory test results that are clearly visible.

Return ONLY valid JSON in this exact structure:

{
  "tests": [
    {
      "test_name": "Test name",
      "value": "Reported value",
      "unit": "Unit or Not specified",
      "reference_range": "Range printed in report or Not provided",
      "flag": "High, Low, Normal, or Not specified",
      "explanation": "Simple explanation of what this test measures"
    }
  ],
  "summary": "A short, simple explanation of the report."
}

Important rules:

1. Do not invent or guess missing test values.
2. Use only information visible in the uploaded report.
3. Preserve the values and units as printed.
4. Mark High or Low only when the report itself indicates this
   or its printed reference range clearly supports that comparison.
5. If a reference range is missing, write Not provided.
6. If a result is unclear or unreadable, do not guess.
7. Do not diagnose diseases or prescribe medicines.
8. Do not recommend treatment.
9. Explain that this information is educational and should be
   discussed with a qualified healthcare professional.
10. If the document is not a laboratory report or cannot be read,
    return an empty tests list and explain the issue in summary.
"""

        document_part = types.Part.from_bytes(
            data=file_bytes,
            mime_type=mime_type
        )

        response = client.models.generate_content(
            model='gemini-3.5-flash-lite',
            contents=[prompt, document_part],
            config=types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=2048,
                response_mime_type='application/json'
            )
        )

        response_text = response.text

        if not response_text:
            raise ValueError('Gemini returned an empty response.')

        result = json.loads(response_text)

        tests = result.get('tests', [])
        summary = result.get('summary', '')

        if not isinstance(tests, list) or not isinstance(summary, str):
            raise ValueError('Gemini returned an unexpected response format.')

        # Validate extracted entries.
        if not all(isinstance(test, dict) for test in tests):
            raise ValueError('Gemini returned invalid extracted data.')

        report.extracted_data = tests
        report.ai_analysis = summary
        report.status = 'Completed'
        report.error_message = ''
        report.extracted_at = timezone.now()
        report.save()

        if record.record_type == 'Prescription':
            success_message = 'Your prescription was analyzed successfully!'
        else:
            success_message = 'Your medical report was analyzed successfully!'

        messages.success(request, success_message)

        return redirect(
            'report_analysis',
            record_id=record.id
        )

    except Exception as error:

        print('MEDICAL DOCUMENT ANALYSIS ERROR:', repr(error))

        if report is None:
            report, created = ExtractedReport.objects.get_or_create(
                medical_record=record
            )

        report.status = 'Failed'
        report.error_message = (
            'The document could not be analyzed. '
            'Please check the document and try again.'
        )
        report.save()

        messages.error(
            request,
            'Document analysis failed. Please try again.'
        )

        return redirect('patient_medical_records')


# --------------------------------------------------
# PATIENT: VIEW GEMINI REPORT OR PRESCRIPTION ANALYSIS
# --------------------------------------------------

@login_required
def report_analysis(request, record_id):

    patient = PatientProfile.objects.filter(
        user=request.user
    ).first()

    if not patient:
        raise Http404

    record = get_object_or_404(
        MedicalRecord,
        id=record_id,
        patient=patient,
        record_type__in=['Report', 'Lab Report', 'Prescription']
    )

    report = ExtractedReport.objects.filter(
        medical_record=record
    ).first()

    return render(
        request,
        'healthcare/report_analysis.html',
        {
            'record': record,
            'report': report
        }
    )


# --------------------------------------------------
# HELPER: EXTRACT NUMERIC TEST VALUE
# --------------------------------------------------

def extract_numeric_value(value):

    if value is None:
        return None

    cleaned = str(value).replace(',', '').strip()

    match = re.search(r'[-+]?\d*\.?\d+', cleaned)

    if not match:
        return None

    try:
        return Decimal(match.group())
    except InvalidOperation:
        return None


# --------------------------------------------------
# HELPER: NORMALIZE UNIT FORMATTING
# --------------------------------------------------

def normalize_unit(unit):

    unit = str(unit or '').strip().casefold()

    replacements = {
        'μ': 'u',
        'µ': 'u',
        '³': '3',
        '²': '2',
        '⁄': '/',
        '×': 'x',
        '−': '-',
        ' ': '',
    }

    for old, new in replacements.items():
        unit = unit.replace(old, new)

    return unit


# --------------------------------------------------
# HELPER: NORMALIZE TEST NAMES
# --------------------------------------------------

def normalize_test_name(name):

    name = str(name or '').strip().casefold()
    name = re.sub(r'[^a-z0-9]', '', name)

    aliases = {
        'totalwbccount': 'wbccount',
        'wbccount': 'wbccount',
        'hematocritpcv': 'hematocrit',
        'hematocrit': 'hematocrit',
    }

    return aliases.get(name, name)


# --------------------------------------------------
# HELPER: CONVERT COMPATIBLE UNITS
# --------------------------------------------------

def get_unit_info(unit):

    normalized = normalize_unit(unit)

    if re.fullmatch(r'10\^?3/u[l]', normalized):
        return 'cells/uL', Decimal('1000')

    if normalized in ('cells/ul', 'cell/ul'):
        return 'cells/uL', Decimal('1')

    if normalized in ('million/ul', 'millions/ul'):
        return 'cells/uL', Decimal('1000000')

    return normalized, Decimal('1')


# --------------------------------------------------
# PATIENT: HISTORICAL MEDICAL REPORT COMPARISON
# --------------------------------------------------

@login_required
def compare_medical_reports(request):

    patient = PatientProfile.objects.filter(
        user=request.user
    ).first()

    if not patient:
        raise Http404

    reports = ExtractedReport.objects.filter(
        medical_record__patient=patient,
        medical_record__record_type='Lab Report',
        status='Completed'
    ).select_related(
        'medical_record'
    ).order_by(
        'medical_record__uploaded_at'
    )

    selected_reports = list(reports)

    older_report = None
    newer_report = None
    comparison_rows = []
    error_message = ''

    def format_value(value):
        formatted = format(value, 'f')

        if '.' in formatted:
            formatted = formatted.rstrip('0').rstrip('.')

        return formatted

    older_id = request.GET.get('older_id')
    newer_id = request.GET.get('newer_id')

    if older_id and newer_id:

        older_report = reports.filter(
            medical_record__id=older_id
        ).first()

        newer_report = reports.filter(
            medical_record__id=newer_id
        ).first()

        if not older_report or not newer_report:

            error_message = 'Please select valid analyzed reports.'

        elif older_report.id == newer_report.id:

            error_message = 'Please select two different reports.'

        elif (
            older_report.medical_record.uploaded_at
            >= newer_report.medical_record.uploaded_at
        ):

            error_message = (
                'The previous report must be older than '
                'the latest report.'
            )

        else:

            old_tests = {
                normalize_test_name(test.get('test_name')): test
                for test in older_report.extracted_data
                if isinstance(test, dict) and test.get('test_name')
            }

            new_tests = {
                normalize_test_name(test.get('test_name')): test
                for test in newer_report.extracted_data
                if isinstance(test, dict) and test.get('test_name')
            }

            for test_name, old_test in old_tests.items():

                new_test = new_tests.get(test_name)

                if not new_test:
                    continue

                old_value = extract_numeric_value(
                    old_test.get('value')
                )

                new_value = extract_numeric_value(
                    new_test.get('value')
                )

                old_unit_raw = str(
                    old_test.get('unit') or ''
                ).strip()

                new_unit_raw = str(
                    new_test.get('unit') or ''
                ).strip()

                old_unit = normalize_unit(old_unit_raw)
                new_unit = normalize_unit(new_unit_raw)

                old_canonical, old_factor = get_unit_info(
                    old_unit_raw
                )

                new_canonical, new_factor = get_unit_info(
                    new_unit_raw
                )

                comparable = (
                    old_value is not None
                    and new_value is not None
                    and old_canonical == new_canonical
                )

                if test_name == 'rbccount' and old_unit != new_unit:
                    comparable = False

                difference = None
                direction = 'Not comparable'

                if comparable:

                    old_converted = old_value * old_factor
                    new_converted = new_value * new_factor

                    difference = new_converted - old_converted

                    if difference > 0:
                        direction = 'Increased'

                    elif difference < 0:
                        direction = 'Decreased'

                    else:
                        direction = 'Unchanged'

                    display_old_value = format_value(old_converted)
                    display_new_value = format_value(new_converted)

                    display_unit = (
                        'cells/μL'
                        if old_canonical == 'cells/uL'
                        else old_unit_raw
                    )

                else:

                    display_old_value = (
                        f"{old_test.get('value', '—')} {old_unit_raw}"
                    ).strip()

                    display_new_value = (
                        f"{new_test.get('value', '—')} {new_unit_raw}"
                    ).strip()

                    display_unit = ''

                comparison_rows.append({
                    'test_name': old_test.get('test_name'),
                    'old_value': display_old_value,
                    'new_value': display_new_value,
                    'unit': display_unit,
                    'difference': (
                        format_value(difference)
                        if difference is not None
                        else None
                    ),
                    'direction': direction,
                    'comparable': comparable,
                })

    return render(
        request,
        'healthcare/compare_reports.html',
        {
            'reports': selected_reports,
            'older_report': older_report,
            'newer_report': newer_report,
            'comparison_rows': comparison_rows,
            'error_message': error_message,
        }
    )


# --------------------------------------------------
# PATIENT: HEALTH ANALYTICS DASHBOARD
# --------------------------------------------------

@login_required
def health_analytics(request):

    patient = PatientProfile.objects.filter(
        user=request.user
    ).first()

    if not patient:
        raise Http404

    records = MedicalRecord.objects.filter(
        patient=patient
    )

    reports = ExtractedReport.objects.filter(
        medical_record__patient=patient,
        medical_record__record_type='Lab Report'
    ).select_related(
        'medical_record'
    )

    total_records = records.count()
    total_reports = reports.count()

    analyzed_reports = reports.filter(
        status='Completed'
    ).count()

    pending_reports = reports.filter(
        status__in=['Pending', 'Processing']
    ).count()

    failed_reports = reports.filter(
        status='Failed'
    ).count()

    trend_groups = {}

    completed_reports = reports.filter(
        status='Completed'
    ).order_by('medical_record__uploaded_at')

    for report in completed_reports:

        report_date = report.medical_record.uploaded_at

        if not report_date:
            continue

        for test in report.extracted_data:

            if not isinstance(test, dict):
                continue

            test_name = str(
                test.get('test_name') or 'Unknown test'
            ).strip()

            value = extract_numeric_value(
                test.get('value')
            )

            unit = str(
                test.get('unit') or 'Unit not specified'
            ).strip()

            if not test_name or value is None:
                continue

            group_key = (
                normalize_test_name(test_name),
                normalize_unit(unit)
            )

            if group_key not in trend_groups:
                trend_groups[group_key] = {
                    'label': test_name,
                    'unit': unit,
                    'points': []
                }

            trend_groups[group_key]['points'].append({
                'date': timezone.localtime(
                    report_date
                ).strftime('%d %b %Y'),
                'timestamp': report_date.timestamp(),
                'value': float(value)
            })

    chart_data = []

    for group in trend_groups.values():

        group['points'].sort(
            key=lambda point: point['timestamp']
        )

        if len(group['points']) >= 2:

            chart_data.append({
                'label': group['label'],
                'unit': group['unit'],
                'points': group['points']
            })

    chart_data = chart_data[:8]

    recent_reports = completed_reports.order_by(
        '-medical_record__uploaded_at'
    )[:5]

    return render(
        request,
        'healthcare/health_analytics.html',
        {
            'total_records': total_records,
            'total_reports': total_reports,
            'analyzed_reports': analyzed_reports,
            'pending_reports': pending_reports,
            'failed_reports': failed_reports,
            'chart_data': chart_data,
            'recent_reports': recent_reports,
        }
    )


# --------------------------------------------------
# PATIENT: DOWNLOAD MEDICAL REPORT PDF SUMMARY
# --------------------------------------------------

@login_required
def download_pdf_summary(request, record_id):

    patient = PatientProfile.objects.filter(
        user=request.user
    ).first()

    if not patient:
        raise Http404

    record = get_object_or_404(
        MedicalRecord,
        id=record_id,
        patient=patient,
        record_type='Lab Report'
    )

    report = ExtractedReport.objects.filter(
        medical_record=record,
        status='Completed'
    ).first()

    if not report:
        messages.error(
            request,
            'A completed AI analysis is required before downloading the PDF summary.'
        )
        return redirect(
            'report_analysis',
            record_id=record.id
        )

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=45,
        leftMargin=45,
        topMargin=45,
        bottomMargin=45,
        title='MediPlusAI Medical Report Summary',
        author='MediPlusAI'
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        'MediPlusTitle',
        parent=styles['Title'],
        fontName='Helvetica-Bold',
        fontSize=22,
        leading=28,
        textColor=colors.HexColor('#176B87'),
        alignment=TA_CENTER,
        spaceAfter=8
    )

    subtitle_style = ParagraphStyle(
        'MediPlusSubtitle',
        parent=styles['Normal'],
        fontSize=10,
        leading=15,
        textColor=colors.HexColor('#64748B'),
        alignment=TA_CENTER,
        spaceAfter=20
    )

    heading_style = ParagraphStyle(
        'MediPlusHeading',
        parent=styles['Heading2'],
        fontName='Helvetica-Bold',
        fontSize=13,
        leading=18,
        textColor=colors.HexColor('#176B87'),
        spaceBefore=14,
        spaceAfter=8
    )

    normal_style = ParagraphStyle(
        'MediPlusNormal',
        parent=styles['BodyText'],
        fontSize=9,
        leading=14,
        textColor=colors.HexColor('#334155'),
        spaceAfter=6
    )

    small_style = ParagraphStyle(
        'MediPlusSmall',
        parent=styles['BodyText'],
        fontSize=8,
        leading=12,
        textColor=colors.HexColor('#475569')
    )

    story = []

    story.append(
        Paragraph('MediPlusAI', title_style)
    )

    story.append(
        Paragraph(
            'PERSONAL MEDICAL REPORT SUMMARY',
            subtitle_style
        )
    )

    story.append(
        Paragraph('Patient and Report Details', heading_style)
    )

    patient_name = (
        request.user.get_full_name()
        or request.user.username
    )

    uploaded_date = timezone.localtime(
        record.uploaded_at
    ).strftime('%d %B %Y, %I:%M %p')

    generated_date = timezone.localtime(
        timezone.now()
    ).strftime('%d %B %Y, %I:%M %p')

    patient_details = [
        [
            Paragraph('<b>Patient Name</b>', normal_style),
            Paragraph(escape(patient_name), normal_style)
        ],
        [
            Paragraph('<b>Username</b>', normal_style),
            Paragraph(escape(request.user.username), normal_style)
        ],
        [
            Paragraph('<b>Report Title</b>', normal_style),
            Paragraph(escape(record.title), normal_style)
        ],
        [
            Paragraph('<b>Record Type</b>', normal_style),
            Paragraph(escape(record.record_type), normal_style)
        ],
        [
            Paragraph('<b>Uploaded On</b>', normal_style),
            Paragraph(uploaded_date, normal_style)
        ],
        [
            Paragraph('<b>PDF Generated On</b>', normal_style),
            Paragraph(generated_date, normal_style)
        ],
    ]

    details_table = Table(
        patient_details,
        colWidths=[1.65 * inch, 4.65 * inch]
    )

    details_table.setStyle(
        TableStyle([
            ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#EAF4F8')),
            ('BACKGROUND', (1, 0), (1, -1), colors.HexColor('#F8FAFC')),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#D9E2EC')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 9),
            ('RIGHTPADDING', (0, 0), (-1, -1), 9),
            ('TOPPADDING', (0, 0), (-1, -1), 7),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ])
    )

    story.append(details_table)

    if record.description:

        story.append(
            Paragraph('Record Description', heading_style)
        )

        story.append(
            Paragraph(
                escape(record.description).replace('\n', '<br/>'),
                normal_style
            )
        )

    story.append(
        Paragraph('Extracted Laboratory Results', heading_style)
    )

    tests = report.extracted_data

    if isinstance(tests, list) and tests:

        table_data = [[
            Paragraph('<b>Test Name</b>', small_style),
            Paragraph('<b>Value</b>', small_style),
            Paragraph('<b>Unit</b>', small_style),
            Paragraph('<b>Reference Range</b>', small_style),
            Paragraph('<b>Flag</b>', small_style),
        ]]

        for test in tests:

            if not isinstance(test, dict):
                continue

            test_name = str(test.get('test_name') or 'Not specified')
            value = str(test.get('value') or 'Not specified')
            unit = str(test.get('unit') or 'Not specified')
            reference_range = str(
                test.get('reference_range') or 'Not provided'
            )
            flag = str(test.get('flag') or 'Not specified')

            table_data.append([
                Paragraph(escape(test_name), small_style),
                Paragraph(escape(value), small_style),
                Paragraph(escape(unit), small_style),
                Paragraph(escape(reference_range), small_style),
                Paragraph(escape(flag), small_style),
            ])

        if len(table_data) > 1:

            results_table = Table(
                table_data,
                colWidths=[
                    1.35 * inch,
                    0.75 * inch,
                    0.85 * inch,
                    1.75 * inch,
                    0.85 * inch
                ],
                repeatRows=1
            )

            results_table.setStyle(
                TableStyle([
                    (
                        'BACKGROUND',
                        (0, 0),
                        (-1, 0),
                        colors.HexColor('#176B87')
                    ),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    (
                        'ROWBACKGROUNDS',
                        (0, 1),
                        (-1, -1),
                        [
                            colors.white,
                            colors.HexColor('#F1F7FA')
                        ]
                    ),
                    (
                        'GRID',
                        (0, 0),
                        (-1, -1),
                        0.4,
                        colors.HexColor('#CBD5E1')
                    ),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 7),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
                ])
            )

            story.append(results_table)

        else:
            story.append(
                Paragraph(
                    'No readable laboratory test values were extracted.',
                    normal_style
                )
            )

    else:
        story.append(
            Paragraph(
                'No laboratory test values are available.',
                normal_style
            )
        )

    story.append(
        Paragraph('Gemini AI Report Explanation', heading_style)
    )

    if report.ai_analysis:

        safe_analysis = escape(
            str(report.ai_analysis)
        ).replace('\n', '<br/>')

        story.append(
            Paragraph(safe_analysis, normal_style)
        )

    else:
        story.append(
            Paragraph(
                'No AI explanation is available for this report.',
                normal_style
            )
        )

    explanations = []

    if isinstance(tests, list):

        for test in tests:

            if not isinstance(test, dict):
                continue

            explanation = str(
                test.get('explanation') or ''
            ).strip()

            test_name = str(
                test.get('test_name') or 'Laboratory Test'
            ).strip()

            if explanation:

                explanations.append(
                    Paragraph(
                        f'<b>{escape(test_name)}</b><br/>'
                        f'{escape(explanation)}',
                        normal_style
                    )
                )

    if explanations:

        story.append(
            Paragraph('Test Descriptions', heading_style)
        )

        story.extend(explanations)

    story.append(Spacer(1, 18))

    disclaimer_text = (
        '<b>Important Medical Disclaimer</b><br/>'
        'This document is an informational summary generated from '
        'the uploaded medical report and its AI-assisted analysis. '
        'It is not a medical diagnosis and must not be used as a '
        'substitute for professional medical advice, diagnosis, '
        'or treatment. Laboratory results should be interpreted '
        'by a qualified healthcare professional in the context '
        "of the patient's health and medical history."
    )

    disclaimer_table = Table(
        [[
            Paragraph(disclaimer_text, small_style)
        ]],
        colWidths=[6.3 * inch]
    )

    disclaimer_table.setStyle(
        TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFF7E6')),
            ('BOX', (0, 0), (-1, -1), 0.7, colors.HexColor('#E8C77B')),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ])
    )

    story.append(disclaimer_table)

    story.append(Spacer(1, 15))

    story.append(
        Paragraph(
            'Generated by MediPlusAI | Your Health Information Companion',
            subtitle_style
        )
    )

    document.build(story)

    buffer.seek(0)

    safe_title = re.sub(
        r'[^a-zA-Z0-9_-]+',
        '_',
        record.title
    ).strip('_') or 'medical_report'

    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/pdf'
    )

    response['Content-Disposition'] = (
        f'attachment; filename="MediPlusAI_{safe_title}_summary.pdf"'
    )

    return response
