import os, glob, time, threading, hmac
from flask import Flask, request, jsonify, render_template_string
from google import genai
from google.genai import types

app = Flask(__name__)
client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))
APP_KEY = os.environ.get("APP_KEY", "")
os.makedirs("static/captures", exist_ok=True)

PROMPTS = {
    1: {
        "name": "Mode 1, MCQ",
        "slow": False,
        "text": (
            "Read the question in this image carefully. First, solve it step-by-step inside <scratchpad>...</scratchpad> tags "
            "to double-check all calculations and grammar rules. Then, outside the tags, write ONLY the spoken answer "
            "in plain English words with ZERO LaTeX, ZERO dollar signs, and ZERO math symbols (for example, write 'w over 5t minus 3' "
            "instead of fractions or symbols). Repeat the answer letter clearly using this exact format: "
            "'[Letter]. Again, [Letter]: [spoken short answer]. [5-word explanation]. Final answer: [Letter].' Keep it under 25 words total."
        )
    },
    2: {
        "name": "Mode 2, Step by Step Math",
        "slow": True,
        "text": (
            "Read any text visible in this image aloud, in natural reading order. "
            "If it is a sign, label, menu, or document, say what it is first, then read the key text. "
            "If there is no readable text, say so. Use plain spoken English with no markdown or symbols. Keep it under 125 words."
        )
    },
    3: {
        "name": "Mode 3, Essay",
        "slow": True,
        "text": (
            "Read the English or foreign-language essay prompt in this image. Write a natural, high-scoring 4-sentence response "
            "in the requested language with ZERO markdown or special symbols, then dictate it clearly with spoken punctuation."
        )
    }
}

STATE = {
    "ping_id": 0,
    "prompt_idx": 1,
    "answer_id": 0,
    "text": "Waiting...",
    "cmd_id": 0,
    "cmd": "",
    "history": []
}
SEEN_IDS = []
LOCK = threading.Lock()
MAX_KEEP = 50
Q_COUNTER = 0

def authorized():
    supplied = request.headers.get("X-Auth") or request.args.get("key", "")
    return bool(APP_KEY) and hmac.compare_digest(supplied, APP_KEY)

HTML_PLAYER = """
<!DOCTYPE html>
<html>
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Receiver</title>
  <style>
    body { background: #000; color: #eee; font-family: -apple-system, sans-serif; text-align: center; padding: 16px; }
    button { width: 95%; padding: 20px; margin: 8px 0; font-size: 18px; border-radius: 14px; border: none; background: #222; color: #fff; }
    button.arm { background: #0a84ff; font-weight: bold; }
    button.prompt { background: #2c2c54; }
    button.danger { background: #8b1e1e; font-weight: bold; }
    #status { font-size: 16px; color: #0f0; margin-top: 12px; word-wrap: break-word; }
  </style>
</head>
<body>
  <button class="arm" onclick="armSystem()">1. TAP TO ARM AUDIO</button>
  <button class="prompt" onclick="sendManualCmd('next_prompt')">SWITCH MODE (1 / 2 / 3)</button>
  <button onclick="replayCurrent()">REPLAY CURRENT</button>
  <button onclick="cycleHistory(-1)">PREVIOUS ANSWER (-1)</button>
  <button onclick="cycleHistory(1)">NEXT ANSWER (+1)</button>
  <button class="danger" onclick="sendManualCmd('clear_confirm')">CLEAR HISTORY</button>
  <p id="status">Open this page with ?key=YOUR_KEY, then tap the blue button</p>
  <video id="cam" autoplay playsinline muted style="width:95%;border-radius:14px;margin-top:8px"></video>
  <canvas id="snap" style="display:none"></canvas>

  <script>
    const KEY = new URLSearchParams(location.search).get('key') || '';
    let lastPing = 0, lastAnswer = 0, lastCmd = 0, audioCtx = null, timer = null;
    let historyList = [], currentIndex = -1;
    const status = document.getElementById('status');


    let camStream = null, wakeLock = null, firstPoll = true;

    async function startCamera() {
      try {
        camStream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } },
          audio: false
        });
        const v = document.getElementById('cam');
        v.srcObject = camStream;
        await v.play();
      } catch (e) {
        status.innerText = "Camera error: " + e;
      }
      try { wakeLock = await navigator.wakeLock.request('screen'); } catch (e) {}
    }

    async function captureFromPhone() {
      const v = document.getElementById('cam');
      if (!camStream || !v.videoWidth) { speakText("Camera not ready"); return; }
      const scale = Math.min(1, 1600 / v.videoWidth);
      const c = document.getElementById('snap');
      c.width = Math.round(v.videoWidth * scale);
      c.height = Math.round(v.videoHeight * scale);
      c.getContext('2d').drawImage(v, 0, 0, c.width, c.height);
      const blob = await new Promise(r => c.toBlob(r, 'image/jpeg', 0.85));
      const id = Date.now() + '-' + Math.floor(Math.random() * 1e6);
      try {
        const res = await fetch('/upload?key=' + encodeURIComponent(KEY), {
          method: 'POST',
          headers: { 'Content-Type': 'image/jpeg', 'X-Photo-Id': id },
          body: blob
        });
        if (!res.ok) status.innerText = "Upload failed: " + res.status;
      } catch (e) {
        status.innerText = "Upload error: " + e;
      }
    }
    

    function playChime(count = 1, freq = 540, stepFreq = 0) {
      try {
        if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
        if (audioCtx.state === 'suspended') audioCtx.resume();
        for (let i = 0; i < count; i++) {
          const osc = audioCtx.createOscillator();
          const gain = audioCtx.createGain();
          osc.frequency.value = freq + (i * stepFreq);
          gain.gain.value = 0.3;
          osc.connect(gain);
          gain.connect(audioCtx.destination);
          osc.start(audioCtx.currentTime + i * 0.15);
          osc.stop(audioCtx.currentTime + i * 0.15 + 0.09);
        }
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

    function replayCurrent() {
      if (currentIndex < 0 || !historyList[currentIndex]) {
        speakText("No saved answers");
        return;
      }
      const item = historyList[currentIndex];
      status.innerText = "Playing #" + item.num + " of " + historyList.length + ": " + item.text;
      speakText("Capture " + item.num + ". " + item.text, item.slow);
    }

    function cycleHistory(step) {
      if (historyList.length === 0) {
        speakText("Empty");
        return;
      }
      currentIndex = Math.max(0, Math.min(historyList.length - 1, currentIndex + step));
      playChime(1, step < 0 ? 400 : 720, 0);
      replayCurrent();
    }

    async function sendManualCmd(cmd) {
      await fetch('/control?cmd=' + cmd + '&key=' + encodeURIComponent(KEY), { method: 'POST' });
    }

    function armSystem() {    
      startCamera();
      status.innerText = "ARMED! Mode 1 active...";
      playChime(1, 540, 0);
      speakText("Armed. Mode 1, MCQ");
      if (timer) clearInterval(timer);
      timer = setInterval(poll, 350);
      setInterval(() => { playChime(1, 30, 0); }, 25000);
    }

    async function poll() {
      try {
        const res = await fetch('/status?t=' + Date.now() + '&key=' + encodeURIComponent(KEY), { cache: 'no-store' });
        if (res.status === 401) { status.innerText = "Bad or missing key"; return; }
        const d = await res.json();
        if (d.history) historyList = d.history;
        if (firstPoll) { lastCmd = d.cmd_id; firstPoll = false; }
        if (d.ping_id > lastPing) {
          lastPing = d.ping_id;
          playChime(1, 540, 0);
          status.innerText = "Photo received (Mode " + d.prompt_idx + ")! Processing...";
        }
        if (d.cmd_id > lastCmd) {
          lastCmd = d.cmd_id;
          if (d.cmd === 'capture') captureFromPhone();
          if (d.cmd === 'replay') replayCurrent();
          if (d.cmd === 'prev') cycleHistory(-1);
          if (d.cmd === 'next') cycleHistory(1);
          if (d.cmd === 'next_prompt') {
            playChime(2, 600, 100);
            status.innerText = "Active: " + d.text;
            speakText(d.text, false);
          }
          if (d.cmd === 'clear_arm') {
            playChime(2, 480, 0);
            status.innerText = "CONFIRM CLEAR: quick tap both buttons now";
            speakText("Confirm clear. Tap both buttons to erase history.");
          }
          if (d.cmd === 'clear_confirm') {
            historyList = [];
            currentIndex = -1;
            playChime(3, 600, -120);
            status.innerText = "History cleared.";
            speakText("History cleared");
          }
        }
        if (d.answer_id > lastAnswer && historyList.length > 0) {
          lastAnswer = d.answer_id;
          currentIndex = historyList.length - 1;
          replayCurrent();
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
    if not authorized():
        return "Unauthorized", 401
    return jsonify(STATE)

@app.route('/control', methods=['POST'])
def control():
    if not authorized():
        return "Unauthorized", 401
    cmd = request.args.get('cmd', '')
    with LOCK:
        if cmd == 'next_prompt':
            STATE["prompt_idx"] = (STATE["prompt_idx"] % 3) + 1
            STATE["text"] = PROMPTS[STATE["prompt_idx"]]["name"]
        elif cmd == 'clear_confirm':
            STATE["history"] = []
            STATE["text"] = "History cleared"
            for f in glob.glob("static/captures/*"):
                try:
                    os.remove(f)
                except Exception:
                    pass
        STATE["cmd_id"] = int(time.time() * 1000)
        STATE["cmd"] = cmd
    return "OK", 200

def process_image(img_bytes, img_path, ts, active_prompt):
    global Q_COUNTER
    response = None
    for model_name in ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.8-flash"]:
        t0 = time.time()
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=[types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"), active_prompt["text"]],
                config=types.GenerateContentConfig(
                    http_options=types.HttpOptions(timeout=15000)   # 15 seconds, in milliseconds
                )
            )
            print(f"{model_name} OK in {time.time() - t0:.1f}s", flush=True)
            break
        except Exception as e:
            print(f"{model_name} failed after {time.time() - t0:.1f}s: {e}", flush=True)
            time.sleep(0.8)
            
    if response is None:
        answer_text = "Sorry, the model is busy. Try again."
    else:
        answer_text = (response.text or "").strip()
        if "</scratchpad>" in answer_text:
            answer_text = answer_text.split("</scratchpad>")[-1].strip()
        answer_text = answer_text.replace("$", "").replace("\\", "").replace("*", "")
        if not answer_text:
            answer_text = "I could not make anything out in that photo."

    with LOCK:
        Q_COUNTER += 1
        STATE["history"].append({
            "num": Q_COUNTER,
            "text": answer_text,
            "slow": active_prompt["slow"],
            "img": img_path
        })
        while len(STATE["history"]) > MAX_KEEP:
            old = STATE["history"].pop(0)
            try:
                os.remove(old["img"])
            except Exception:
                pass
        STATE["answer_id"] = ts
        STATE["text"] = answer_text

@app.route('/upload', methods=['POST'])
def upload():
    if not authorized():
        return "Unauthorized", 401

    photo_id = request.headers.get("X-Photo-Id", "")
    with LOCK:
        if photo_id and photo_id in SEEN_IDS:
            return "OK", 200            # duplicate retry, already handled
        if photo_id:
            SEEN_IDS.append(photo_id)
            del SEEN_IDS[:-50]
        active_prompt = PROMPTS[STATE["prompt_idx"]]

    ts = int(time.time() * 1000)
    img_bytes = request.data
    if not img_bytes:
        return "Empty body", 400

    img_path = f"static/captures/q_{ts}.jpg"
    with open(img_path, "wb") as f:
        f.write(img_bytes)

    with LOCK:
        STATE["ping_id"] = ts

    threading.Thread(
        target=process_image,
        args=(img_bytes, img_path, ts, active_prompt),
        daemon=True
    ).start()
    return "OK", 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 5000)))
