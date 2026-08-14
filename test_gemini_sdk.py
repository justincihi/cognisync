import google.generativeai as genai
import os

api_key = os.environ.get('GEMINI_API_KEY')
print(f"Testing with key starting with: {api_key[:5]}...")

genai.configure(api_key=api_key)

try:
    model = genai.GenerativeModel('gemini-2.5-flash')
    response = model.generate_content("Say hello!")
    print(f"Success! Response: {response.text}")
except Exception as e:
    print(f"SDK Test Failed: {e}")
