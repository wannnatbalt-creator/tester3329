import os, time
from flask import Flask, request, jsonify, render_template_string
from google import genai
from google.genai import types
from gtts import gTTS

app = Flask(__name__)
client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))
os.makedirs("static/captures", exist_ok=True)

STATE = {
    "ping_id": 0,
    "ping_mode": "mcq",
    "answer_id": 0,
    "audio_url": "",
    "text": "Waiting...",
    "cmd_id": 0,
    "cmd": ""
}

HTML_PLAYER = """
<!DOCTYPE html>
<html>
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Receiver</title>
  <style>
    body { background: #000; color: #eee; font-family: -apple-system, sans-serif; text-align: center; padding: 20px; }
    button { width: 95%; padding: 28px; margin: 12px 0; font-size: 20px; border-radius: 14px; border: none; background: #222; color: #fff; }
    button.arm { background: #0a84ff; font-weight: bold; }
    #status { font-size: 16px; color: #0f0; margin-top: 15px; word-wrap: break-word; }
  </style>
</head>
<body>
  <button class="arm" onclick="armSystem()">1. TAP TO ARM AUDIO</button>
  <button onclick="speakText(lastText, lastMode === 'essay')">REPLAY ANSWER</button>
  <button onclick="speakText(lastText, lastMode === 'essay')">RESTART SPEECH</button>
  <p id="status">Tap blue button before putting phone in pocket</p>

  <script>
    let lastPing = 0, lastAnswer = 0, lastCmd = 0, audioCtx = null, timer = null;
    let lastText = "", lastMode = "mcq";
    const status = document.getElementById('status');

    function playChime(doubleBeep = false) {
      try {
        if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
        if (audioCtx.state === 'suspended') audioCtx.resume();
        const playTone = (delay) => {
          const osc = audioCtx.createOscillator();
          const gain = audioCtx.createGain();
          osc.frequency.value = 540;
          gain.gain.value = 0.3;
          osc.connect(gain);
          gain.connect(audioCtx.destination);
          osc.start(audioCtx.currentTime + delay);
          osc.stop(audioCtx.currentTime + delay + 0.1);
        };
        playTone(0);
        if (doubleBeep) playTone(0.16);
      } catch (e) {}
    }

    function speakText(text, slow = false) {
      if (!text) return;
      try {
        window.speechSynthesis.cancel();
        const utter = new SpeechSynthesisUtterance(text);
        utter.rate = slow ? 0.85 : 1.05;
        window.speechSynthesis.speak(utter);
      } catch (e) {
        status.innerText = "Speech error: " + e;
      }
    }

    function armSystem() {
      status.innerText = "ARMED! Listening for uploads...";
      playChime(false);
      speakText("Armed");
      if (timer) clearInterval(timer);
      timer = setInterval(poll, 400);
    }

    async function poll() {
      try {
        const res = await fetch('/status?t=' + Date.now(), { cache: 'no-store' });
        const d = await res.json();

        if (d.ping_id > lastPing) {
          lastPing = d.ping_id;
          lastMode = d.ping_mode;
          playChime(d.ping_mode === 'essay');
          status.innerText = "Photo received (" + d.ping_mode + ")! Solving...";
        }
        if (d.cmd_id > lastCmd) {
          lastCmd = d.cmd_id;
          if (d.cmd === 'rewind' || d.cmd === 'forward') {
            speakText(lastText, lastMode === 'essay');
          }
        }
        if (d.answer_id > lastAnswer && d.text) {
          lastAnswer = d.answer_id;
          lastText = d.text;
          status.innerText = "Answer: " + d.text;
          speakText(d.text, d.ping_mode === 'essay');
        }
      } catch (e) {
        status.innerText = "Poll error: " + e;
      }
    }
  </script>
</body>
</html>
"""



@app.route('/')
def index():
    return render_template_string(HTML_PLAYER)

@app.route('/status')
def status():
    return jsonify(STATE)

@app.route('/control', methods=['POST'])
def control():
    cmd = request.args.get('cmd', '')
    STATE["cmd_id"] = int(time.time() * 1000)
    STATE["cmd"] = cmd
    return "OK", 200

@app.route('/upload', methods=['POST'])
def upload():
    mode = request.args.get('mode', 'mcq')
    ts = int(time.time() * 1000)
    STATE["ping_id"] = ts
    STATE["ping_mode"] = mode

    img_path = f"static/captures/q_{ts}.jpg"
    audio_path = f"static/captures/a_{ts}.mp3"
    img_bytes = request.data

    with open(img_path, "wb") as f:
        f.write(img_bytes)

    prompt = (
        "Read the question in this image carefully. First, solve it step-by-step inside <scratchpad>...</scratchpad> tags "
        "to double-check all calculations and grammar rules. Then, outside the tags, write ONLY the spoken answer "
        "in plain English words with ZERO LaTeX, ZERO dollar signs, and ZERO math symbols (for example, write 'w over 5t minus 3' "
        "instead of fractions or symbols). Give ONLY the final answer letter, the spoken short answer, and one 5-word explanation under 20 words total."
        if mode == "mcq" else
        "Read the English or foreign-language essay prompt in this image. Write a natural, high-scoring 3-sentence response "
        "in the requested language with ZERO markdown or special symbols, then dictate it clearly with punctuation."
    )


    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"), prompt]
        )
    except Exception:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=[types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"), prompt]
        )

    answer_text = response.text.strip()
    if "</scratchpad>" in answer_text:
        answer_text = answer_text.split("</scratchpad>")[-1].strip()

    tts = gTTS(text=answer_text, lang="en", slow=(mode == "essay"))
    tts.save(audio_path)

    STATE["answer_id"] = ts
    STATE["audio_url"] = f"/{audio_path}"
    STATE["text"] = answer_text
    return "OK", 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 5000)))
