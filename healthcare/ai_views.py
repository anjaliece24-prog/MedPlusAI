
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from .models import PatientProfile


# Load Gemini API key from the root .env file
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

api_key = os.getenv("GEMINI_API_KEY")

# Limit each API request to 20 seconds and disable hidden SDK retries.
client = None

if api_key:
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=20000,
            retry_options=types.HttpRetryOptions(attempts=1)
        )
    )


# Display the AI Assistant page
@login_required
def ai_assistant_page(request):

    if not PatientProfile.objects.filter(user=request.user).exists():
        return JsonResponse(
            {"error": "Only registered patients can access this page."},
            status=403
        )

    return render(request, "healthcare/ai_assistant.html")


# Generate answers using Google Gemini
@login_required
@require_POST
def ai_health_assistant(request):

    if not PatientProfile.objects.filter(user=request.user).exists():
        return JsonResponse(
            {"error": "Only registered patients can use this assistant."},
            status=403
        )

    question = request.POST.get("message", "").strip()

    if not question:
        return JsonResponse(
            {"error": "Please enter a question."},
            status=400
        )

    if len(question) > 2000:
        return JsonResponse(
            {"error": "Please keep your question below 2000 characters."},
            status=400
        )

    if client is None:
        return JsonResponse(
            {"error": "Gemini API key is not configured."},
            status=500
        )

    prompt = (
        "You are MediPlusAI, a friendly health information assistant. "
        "Explain general medical terms and health information in simple "
        "language. Keep answers clear, concise and easy to understand. "
        "Help users prepare questions for qualified doctors. "
        "Do not diagnose diseases or prescribe medicines. "
        "Never replace professional medical advice. "
        "For potentially life-threatening symptoms, advise immediate "
        "emergency medical care.\n\n"
        f"Patient's question: {question}"
    )

    # Make at most two attempts for temporary server errors.
    for attempt in range(2):

        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    max_output_tokens=512,
                    thinking_config=types.ThinkingConfig(
                        thinking_level="MINIMAL"
                    )
                )
            )

            answer = response.text

            if not answer:
                return JsonResponse(
                    {
                        "error": (
                            "Gemini returned an empty answer. "
                            "Please try asking in a different way."
                        )
                    },
                    status=503
                )

            return JsonResponse({"answer": answer})

        except Exception as e:

            error_code = getattr(e, "code", None)

            print("GEMINI ERROR:", repr(e))

            # Retry only temporary API errors once.
            if error_code in (429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(1)
                continue

            return JsonResponse(
                {
                    "error": (
                        "Gemini is temporarily unavailable. "
                        "Please try again in a moment."
                    )
                },
                status=503
            )

    return JsonResponse(
        {"error": "Please try again later."},
        status=503
    )
