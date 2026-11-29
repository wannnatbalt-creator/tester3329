import os, time, base64
from flask import Flask, request, jsonify, render_template_string
from openai import OpenAI

app = Flask(__name__)
client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))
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
    #status { font-size: 14px; color: #888; margin-top: 15px; }
  </style>
</head>
<body>
  <button class="arm" onclick="armSystem()">1. TAP TO ARM AUDIO</button>
  <button onclick="skip(-5)">REWIND 5 SEC</button>
  <button onclick="skip(5)">FORWARD 5 SEC</button>
  <p id="status">Tap blue button before putting phone in pocket</p>
  <audio id="player" preload="auto"></audio>

  <script>
    let lastPing = 0, lastAnswer = 0, lastCmd = 0, audioCtx = null;
    const player = document.getElementById('player');
    const status = document.getElementById('status');

    function playChime(doubleBeep = false) {
      if (!audioCtx) return;
      const playTone = (delay) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.frequency.value = 540;
        gain.gain.value = 0.15;
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(audioCtx.currentTime + delay);
        osc.stop(audioCtx.currentTime + delay + 0.08);
      };
      playTone(0);
      if (doubleBeep) playTone(0.14);
    }

    function armSystem() {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      playChime(false);
      player.src = "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";
      player.play().then(() => {
        status.innerText = "ARMED! Single-button controls active...";
        setInterval(poll, 350);
      });
    }

    function skip(s) {
      if (!player.src) return;
      player.currentTime = Math.max(0, Math.min(player.duration || 999, player.currentTime + s));
      player.play();
    }

    async function poll() {
      try {
        const res = await fetch('/status');
        const d = await res.json();

        if (d.ping_id > lastPing) {
          lastPing = d.ping_id;
          playChime(d.ping_mode === 'essay'); // 1 blip = MCQ, 2 blips = Essay
          status.innerText = "Photo received (" + d.ping_mode + ")! Solving...";
        }
        if (d.cmd_id > lastCmd) {
          lastCmd = d.cmd_id;
          if (d.cmd === 'rewind') skip(-5);
          if (d.cmd === 'forward') skip(5);
        }
        if (d.answer_id > lastAnswer && d.audio_url) {
          lastAnswer = d.answer_id;
          status.innerText = "Answer: " + d.text;
          player.src = d.audio_url + "?t=" + Date.now();
          player.play();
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

    with open(img_path, "wb") as f:
        f.write(request.data)

    with open(img_path, "rb") as f:
        b64_img = base64.b64encode(f.read()).decode('utf-8')

    prompt = (
        "Read the multiple-choice question. Give ONLY the correct letter, the short answer, "
        "and one 5-word obscure fact. Under 20 words total."
        if mode == "mcq" else
        "Read the essay prompt. Write a natural 3-sentence response in the requested language, "
        "then dictate it slowly with punctuation so someone can write it down."
    )

    chat = client.chat.completions.create(
        model="gpt-4o",
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}}
            ]
        }]
    )
    answer_text = chat.choices.message.content

    speech = client.audio.speech.create(
        model="tts-1",
        voice="onyx",
        speed=0.92 if mode == "essay" else 1.1,
        input=answer_text
    )
    speech.stream_to_file(audio_path)

    STATE["answer_id"] = ts
    STATE["audio_url"] = f"/{audio_path}"
    STATE["text"] = answer_text
    return "OK", 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 5000)))
