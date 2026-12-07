
from datetime import date, time

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import get_user_model, login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import PatientProfile, DoctorProfile, Appointment

User = get_user_model()


def home(request):
    return render(request, 'healthcare/home.html')


def register(request):
    error = None

    if request.method == 'POST':
        full_name = request.POST.get('full_name', '').strip()
        email = request.POST.get('email', '').strip().lower()
        phone = request.POST.get('phone', '').strip()
        password = request.POST.get('password', '')
        confirm_password = request.POST.get('confirm_password', '')

        if not all([full_name, email, phone, password, confirm_password]):
            error = "Please fill in all fields."
        elif password != confirm_password:
            error = "Passwords do not match."
        elif len(password) < 8:
            error = "Password must contain at least 8 characters."
        elif User.objects.filter(email__iexact=email).exists():
            error = "An account with this email already exists."
        else:
            user = User.objects.create_user(
                username=email,
                email=email,
                password=password,
                first_name=full_name
            )
            PatientProfile.objects.create(user=user, phone=phone)
            login(request, user)
            return redirect('dashboard')

    return render(request, 'healthcare/register.html', {'error': error})


def user_login(request):
    error = None

    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')

        user = authenticate(request, username=email, password=password)

        if user is not None:
            if PatientProfile.objects.filter(user=user).exists():
                login(request, user)
                return redirect('dashboard')
            error = "This account is not registered as a patient."
        else:
            error = "Invalid email or password."

    return render(request, 'healthcare/login.html', {'error': error})


@login_required
def dashboard(request):
    try:
        patient = PatientProfile.objects.get(user=request.user)
    except PatientProfile.DoesNotExist:
        return redirect('home')

    appointments = Appointment.objects.filter(
        patient=patient
    ).select_related('doctor__user').order_by(
        '-appointment_date', '-appointment_time'
    )

    return render(request, 'healthcare/dashboard.html', {
        'patient': patient,
        'appointments': appointments,
    })


def doctor_register(request):
    error = None

    if request.method == 'POST':
        full_name = request.POST.get('full_name', '').strip()
        email = request.POST.get('email', '').strip().lower()
        phone = request.POST.get('phone', '').strip()
        specialization = request.POST.get('specialization', '').strip()
        qualification = request.POST.get('qualification', '').strip()
        experience = request.POST.get('experience', '').strip()
        password = request.POST.get('password', '')
        confirm_password = request.POST.get('confirm_password', '')

        if not all([
            full_name, email, phone, specialization,
            qualification, experience, password, confirm_password
        ]):
            error = "Please fill in all fields."
        elif password != confirm_password:
            error = "Passwords do not match."
        elif len(password) < 8:
            error = "Password must contain at least 8 characters."
        elif User.objects.filter(email__iexact=email).exists():
            error = "An account with this email already exists."
        else:
            try:
                experience_years = int(experience)
                if experience_years < 0:
                    raise ValueError
            except ValueError:
                error = "Please enter a valid experience in years."

            if error is None:
                user = User.objects.create_user(
                    username=email,
                    email=email,
                    password=password,
                    first_name=full_name
                )
                DoctorProfile.objects.create(
                    user=user,
                    phone=phone,
                    specialization=specialization,
                    qualification=qualification,
                    experience=experience_years
                )
                login(request, user)
                return redirect('doctor_dashboard')

    return render(request, 'healthcare/doctor_register.html', {
        'error': error
    })


@login_required
def doctor_dashboard(request):
    try:
        doctor = DoctorProfile.objects.get(user=request.user)
    except DoctorProfile.DoesNotExist:
        return redirect('home')

    appointments = Appointment.objects.filter(
        doctor=doctor
    ).select_related('patient__user').order_by(
        '-appointment_date', '-appointment_time'
    )

    return render(request, 'healthcare/doctor_dashboard.html', {
        'doctor': doctor,
        'appointments': appointments,
        'pending_count': appointments.filter(status='Pending').count(),
        'patient_count': appointments.values('patient').distinct().count(),
    })


def doctor_login(request):
    error = None

    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')

        user = authenticate(request, username=email, password=password)

        if user is not None:
            if DoctorProfile.objects.filter(user=user).exists():
                login(request, user)
                return redirect('doctor_dashboard')
            error = "This account is not registered as a doctor."
        else:
            error = "Invalid email or password."

    return render(request, 'healthcare/doctor_login.html', {
        'error': error
    })


@login_required
def book_appointment(request):
    try:
        patient = PatientProfile.objects.get(user=request.user)
    except PatientProfile.DoesNotExist:
        return redirect('home')

    doctors = DoctorProfile.objects.select_related('user').all()
    error = None

    if request.method == 'POST':
        doctor_id = request.POST.get('doctor')
        appointment_date = request.POST.get('appointment_date')
        appointment_time = request.POST.get('appointment_time')
        reason = request.POST.get('reason', '').strip()

        doctor = DoctorProfile.objects.filter(id=doctor_id).first()

        if not doctor:
            error = "Please select a valid doctor."
        elif not appointment_date or not appointment_time or not reason:
            error = "Please fill in all fields."
        else:
            try:
                selected_date = date.fromisoformat(appointment_date)
                selected_time = time.fromisoformat(appointment_time)

                now = timezone.localtime()

                if selected_date < timezone.localdate():
                    error = "Please select today or a future date."
                elif selected_date == timezone.localdate() and selected_time <= now.time():
                    error = "Please select a future time."
                elif Appointment.objects.filter(
                    doctor=doctor,
                    appointment_date=selected_date,
                    appointment_time=selected_time,
                    status__in=['Pending', 'Approved']
                ).exists():
                    error = "This time slot is already booked. Please choose another."
                else:
                    Appointment.objects.create(
                        patient=patient,
                        doctor=doctor,
                        appointment_date=selected_date,
                        appointment_time=selected_time,
                        reason=reason
                    )
                    messages.success(
                        request,
                        "Your appointment request has been submitted!"
                    )
                    return redirect('dashboard')

            except ValueError:
                error = "Please enter a valid date and time."

    return render(request, 'healthcare/book_appointment.html', {
        'doctors': doctors,
        'error': error,
        'today': timezone.localdate(),
    })


@login_required
@require_POST
def update_appointment_status(request, appointment_id):
    try:
        doctor = DoctorProfile.objects.get(user=request.user)
    except DoctorProfile.DoesNotExist:
        return redirect('home')

    appointment = get_object_or_404(
        Appointment,
        id=appointment_id,
        doctor=doctor
    )

    new_status = request.POST.get('status')

    if new_status in ['Approved', 'Rejected', 'Completed']:
        if appointment.status == 'Pending' or (
            appointment.status == 'Approved' and new_status == 'Completed'
        ):
            appointment.status = new_status
            appointment.save(update_fields=['status'])
            messages.success(
                request,
                f"Appointment marked as {new_status}."
            )
        else:
            messages.error(request, "This appointment cannot be updated.")

    return redirect('doctor_dashboard')


def user_logout(request):
    logout(request)
    return redirect('home')
