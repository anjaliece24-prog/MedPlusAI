
from django.urls import path

from . import views
from . import record_views
from . import ai_views


urlpatterns = [

    # Home and Authentication
    path('', views.home, name='home'),
    path('register/', views.register, name='register'),
    path('login/', views.user_login, name='login'),
    path('logout/', views.user_logout, name='logout'),

    # Patient Dashboard
    path('dashboard/', views.dashboard, name='dashboard'),

    # Doctor Authentication and Dashboard
    path('doctor/register/', views.doctor_register, name='doctor_register'),
    path('doctor/login/', views.doctor_login, name='doctor_login'),
    path('doctor/dashboard/', views.doctor_dashboard, name='doctor_dashboard'),

    # Appointments
    path(
        'book-appointment/',
        views.book_appointment,
        name='book_appointment'
    ),
    path(
        'doctor/appointment/<int:appointment_id>/update/',
        views.update_appointment_status,
        name='update_appointment_status'
    ),

    # Patient Medical Records
    path(
        'medical-records/upload/',
        record_views.upload_medical_record,
        name='upload_medical_record'
    ),
    path(
        'medical-records/',
        record_views.patient_medical_records,
        name='patient_medical_records'
    ),

    # Doctor Medical Records
    path(
        'doctor/medical-records/',
        record_views.doctor_medical_records,
        name='doctor_medical_records'
    ),

    # Protected Document Download
    path(
        'medical-records/download/<int:record_id>/',
        record_views.download_medical_record,
        name='download_medical_record'
    ),

    # Gemini Report Analysis
    path(
        'medical-records/<int:record_id>/analyze/',
        record_views.analyze_medical_report,
        name='analyze_medical_report'
    ),
    path(
        'medical-records/<int:record_id>/analysis/',
        record_views.report_analysis,
        name='report_analysis'
    ),

    # Historical Report Comparison
    path(
        'medical-records/compare/',
        record_views.compare_medical_reports,
        name='compare_medical_reports'
    ),

    # Download Medical Report PDF Summary
    path(
        'medical-records/<int:record_id>/pdf-summary/',
        record_views.download_pdf_summary,
        name='download_pdf_summary'
    ),

    # Health Analytics Dashboard
    path(
        'health-analytics/',
        record_views.health_analytics,
        name='health_analytics'
    ),

    # Gemini AI Health Assistant
    path(
        'ai-assistant/',
        ai_views.ai_assistant_page,
        name='ai_assistant_page'
    ),
    path(
        'ai-assistant/chat/',
        ai_views.ai_health_assistant,
        name='ai_health_assistant'
    ),
]
