import os, glob, time
from flask import Flask, request, jsonify, render_template_string
from google import genai
from google.genai import types

app = Flask(__name__)
client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))
os.makedirs("static/captures", exist_ok=True)

PROMPTS = {
    1: {
        "name": "Prompt 1, Multiple Choice",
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
        "name": "Prompt 2, Step by Step Math",
        "slow": False,
        "text": (
            "Read the math or science problem in this image carefully. First, verify every step inside <scratchpad>...</scratchpad> tags. "
            "Then, outside the tags, explain the solution concisely in plain spoken English words with ZERO LaTeX, ZERO dollar signs, "
            "and ZERO math symbols so it reads naturally aloud. Give the key steps and state the final answer twice at the end. Keep under 55 words."
        )
    },
    3: {
        "name": "Prompt 3, Essay Dictation",
        "slow": True,
        "text": (
            "Read the English or foreign-language essay prompt in this image. Write a natural, high-scoring 3-sentence response "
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
  <button class="prompt" onclick="sendManualCmd('next_prompt')">SWITCH PROMPT (1 / 2 / 3)</button>
  <button onclick="replayCurrent()">REPLAY CURRENT</button>
  <button onclick="cycleHistory(-1)">PREVIOUS ANSWER (-1)</button>
  <button onclick="cycleHistory(1)">NEXT ANSWER (+1)</button>
  <button class="danger" onclick="sendManualCmd('clear_confirm')">DELETE ALL SAVED</button>
  <p id="status">Tap blue button before putting phone in pocket</p>

  <script>
    let lastPing = 0, lastAnswer = 0, lastCmd = 0, audioCtx = null, timer = null;
    let historyList = [], currentIndex = -1;
    const status = document.getElementById('status');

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
      speakText("Question " + item.num + ". " + item.text, item.slow);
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
      await fetch('/control?cmd=' + cmd, { method: 'POST' });
    }

    function armSystem() {
      status.innerText = "ARMED! 2-Button Controls Active (Prompt 1)...";
      playChime(1, 540, 0);
      speakText("Armed. Prompt 1");
      if (timer) clearInterval(timer);
      timer = setInterval(poll, 350);
      setInterval(() => { playChime(1, 30, 0); }, 25000);
    }

    async function poll() {
      try {
        const res = await fetch('/status?t=' + Date.now(), { cache: 'no-store' });
        const d = await res.json();
        if (d.history) historyList = d.history;

        if (d.ping_id > lastPing) {
          lastPing = d.ping_id;
          playChime(1, 540, 0);
          status.innerText = "Photo received (Prompt " + d.prompt_idx + ")! Solving...";
        }
        if (d.cmd_id > lastCmd) {
          lastCmd = d.cmd_id;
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
            status.innerText = "CONFIRM DELETE: Quick tap both buttons now!";
            speakText("Confirm delete. Tap both buttons to erase all.");
          }
          if (d.cmd === 'clear_confirm') {
            historyList = [];
            currentIndex = -1;
            playChime(3, 600, -120);
            status.innerText = "All saved answers deleted.";
            speakText("All deleted");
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
    return jsonify(STATE)

@app.route('/control', methods=['POST'])
def control():
    cmd = request.args.get('cmd', '')
    if cmd == 'next_prompt':
        STATE["prompt_idx"] = (STATE["prompt_idx"] % 3) + 1
        STATE["text"] = PROMPTS[STATE["prompt_idx"]]["name"]
    elif cmd == 'clear_confirm':
        STATE["history"] = []
        STATE["text"] = "All deleted"
        for f in glob.glob("static/captures/*"):
            try:
                os.remove(f)
            except Exception:
                pass
    STATE["cmd_id"] = int(time.time() * 1000)
    STATE["cmd"] = cmd
    return "OK", 200

@app.route('/upload', methods=['POST'])
def upload():
    ts = int(time.time() * 1000)
    STATE["ping_id"] = ts
    img_bytes = request.data
    img_path = f"static/captures/q_{ts}.jpg"

    with open(img_path, "wb") as f:
        f.write(img_bytes)

    active_prompt = PROMPTS[STATE["prompt_idx"]]
    prompt_text = active_prompt["text"]

    response = None
    for model_name in ["gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-2.5-pro", "gemini-2.5-flash"]:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=[types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"), prompt_text]
            )
            break
        except Exception:
            time.sleep(0.8)

    if response is None:
        return "ERROR: Models busy", 503

    answer_text = response.text.strip()
    if "</scratchpad>" in answer_text:
        answer_text = answer_text.split("</scratchpad>")[-1].strip()
    answer_text = answer_text.replace("$", "").replace("\\", "")

    q_num = len(STATE["history"]) + 1
    STATE["history"].append({
        "num": q_num,
        "text": answer_text,
        "slow": active_prompt["slow"],
        "img": img_path
    })
    STATE["answer_id"] = ts
    STATE["text"] = answer_text
    return "OK", 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 5000)))
