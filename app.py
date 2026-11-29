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
  <button onclick="replay()">REPLAY ANSWER</button>
  <button onclick="skip(-5)">REWIND 5 SEC</button>
  <button onclick="skip(5)">FORWARD 5 SEC</button>
  <p id="status">Tap blue button before putting phone in pocket</p>
  <audio id="player" playsinline></audio>

  <script>
    let lastPing = 0, lastAnswer = 0, lastCmd = 0, audioCtx = null, currentAnswerUrl = "";
    const SILENT_WAV = "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";
    const player = document.getElementById('player');
    const status = document.getElementById('status');

    function playChime(doubleBeep = false) {
      if (!audioCtx) return;
      if (audioCtx.state === 'suspended') audioCtx.resume();
      const playTone = (delay) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.frequency.value = 540;
        gain.gain.value = 0.25;
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(audioCtx.currentTime + delay);
        osc.stop(audioCtx.currentTime + delay + 0.09);
      };
      playTone(0);
      if (doubleBeep) playTone(0.15);
    }

    function armSystem() {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      playChime(false);
      player.src = SILENT_WAV;
      player.loop = true;
      player.play().then(() => {
        status.innerText = "ARMED! Ready for photo...";
        setInterval(poll, 400);
      }).catch(err => {
        status.innerText = "Audio blocked: " + err;
      });
    }

    function replay() {
      if (!currentAnswerUrl) return;
      player.loop = false;
      player.src = currentAnswerUrl + "?t=" + Date.now();
      player.play();
    }

    function skip(s) {
      if (!currentAnswerUrl) return;
      player.currentTime = Math.max(0, Math.min(player.duration || 999, player.currentTime + s));
      player.play();
    }

    async function poll() {
      try {
        const res = await fetch('/status');
        const d = await res.json();

        if (d.ping_id > lastPing) {
          lastPing = d.ping_id;
          playChime(d.ping_mode === 'essay');
          status.innerText = "Photo received (" + d.ping_mode + ")! Solving...";
        }
        if (d.cmd_id > lastCmd) {
          lastCmd = d.cmd_id;
          if (d.cmd === 'rewind') skip(-5);
          if (d.cmd === 'forward') skip(5);
        }
        if (d.answer_id > lastAnswer && d.audio_url) {
          lastAnswer = d.answer_id;
          currentAnswerUrl = d.audio_url;
          status.innerText = "Answer: " + d.text;
          player.loop = false;
          player.src = currentAnswerUrl + "?t=" + Date.now();
          player.play().catch(e => {
            status.innerText = "Tap REPLAY (" + e + "): " + d.text;
          });
        }
      } catch (e) {}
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
        "to double-check all calculations and grammar rules. Then, outside the tags, give ONLY the final answer letter, "
        "the short answer, and one 5-word explanation under 20 words total."
        if mode == "mcq" else
        "Read the English or foreign-language essay prompt in this image. Write a natural, high-scoring 3-sentence response "
        "in the requested language, then dictate it clearly with punctuation so someone can transcribe it."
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
