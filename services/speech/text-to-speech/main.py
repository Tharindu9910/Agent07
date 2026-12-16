import os
import functions_framework
import requests
from flask import Response

DEEPGRAM_API_KEY = os.environ["DEEPGRAM_API_KEY"]
DEEPGRAM_URL = "https://api.deepgram.com/v1/speak?model=aura-2-thalia-en"

def text_to_speech(input_text, dg_headers, headers):
    try:
        response = requests.post(DEEPGRAM_URL, headers=dg_headers, data=input_text, timeout=30)
        if response.status_code == 200:
            return Response(
                response.content,
                mimetype="audio/mpeg",
                headers={
                    "Content-Disposition": "inline; filename=output.mp3",
                    "Access-Control-Allow-Origin": "*"
                })
        else:
            return (f"Deepgram Error: {response.text}", response.status_code, headers)
    except Exception as e:
        return f"Internal Server Error: {str(e)}", 500, headers

@functions_framework.http
def get_message(request):
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        "Access-Control-Max-Age": "3600",
    }

    if request.method == "OPTIONS":
        return ("", 204, headers)

    if request.method != "POST":
        return ("Method Not Allowed", 405, headers)

    json_data = request.get_json(silent=True)

    if not json_data:
        return ("Missing data in request body", 400,headers)

    message = json_data.get("message")

    if not message:
        return ("Missing text in request body", 400,headers)

    dg_headers = {
        "Authorization": f"Token {DEEPGRAM_API_KEY}",
        "Content-Type": "text/plain"
    }
    reply = f"Reply: {message}"
    return text_to_speech(reply,dg_headers,headers)
