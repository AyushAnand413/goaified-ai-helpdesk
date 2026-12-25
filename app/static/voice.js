// All audio stays on this machine. The backend sends only sanitized text for inference.
const synth = window.speechSynthesis;
synth?.getVoices();
let speaker, active, waiting;
const $ = id => document.getElementById(id);

export function stopSpeech() {
  const previous = speaker;
  speaker = null;
  if (previous) {
    synth.cancel();
    previous.reset();
  }
}

export function listen(answer, button, label, status) {
  if (speaker?.button === button) return stopSpeech();
  stopSpeech();
  const voice = synth?.getVoices().find(v => v.localService && /^en[-_]/i.test(v.lang));
  if (!voice) return status("No local English voice is available. You can still read your answer.");
  const speech = new SpeechSynthesisUtterance(answer);
  speech.voice = voice;
  const reset = () => {
    label("Replay", "volume");
    status("");
  };
  speaker = {button, reset};
  label("Stop", "stop");
  speech.onend = speech.onerror = event => {
    if (speaker?.button !== button || speaker.reset !== reset) return;
    speaker = null;
    reset();
    if (event.type === "error") status("Playback failed. Choose Replay to try again.");
  };
  synth.speak(speech);
}

function release(recording) {
  clearInterval(recording.timer);
  cancelAnimationFrame(recording.frame);
  recording.stream.getTracks().forEach(track => track.stop());
  recording.audio?.close().catch(() => {});
}

function waveform(recording) {
  const canvas = $("wave");
  const ctx = canvas.getContext("2d");
  const audio = recording.audio = new AudioContext();
  const analyser = audio.createAnalyser();
  analyser.fftSize = 512;
  audio.createMediaStreamSource(recording.stream).connect(analyser);
  const samples = new Uint8Array(analyser.fftSize);
  const levels = new Float32Array(analyser.fftSize);
  recording.elapsed = 0;
  recording.start = recording.lastSound = performance.now();
  recording.timer = setInterval(() => {
    if (active !== recording || recording.recorder.state !== "recording") return;
    const now = performance.now();
    analyser.getFloatTimeDomainData(levels);
    let energy = 0;
    for (const value of levels) energy += value * value;
    if (Math.sqrt(energy / levels.length) >= 0.01) recording.lastSound = now;
    const total = recording.elapsed + now - recording.start;
    const limit = total >= 120000;
    if (!limit && now - recording.lastSound < 5000) return;
    recording.elapsed = total;
    recording.limit = limit;
    recording.recorder.pause();
    recording.stream.getTracks().forEach(track => track.enabled = false);
    recording.paused(limit);
  }, 100);
  function draw() {
    if (recording !== active) return;
    const live = recording.recorder.state === "recording" ? performance.now() - recording.start : 0;
    const elapsed = Math.floor((recording.elapsed + live) / 1000);
    $("duration").textContent = Math.floor(elapsed / 60) + ":" + String(elapsed % 60).padStart(2,"0");
    analyser.getByteTimeDomainData(samples);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#11715e";
    for (let i=0; i<40; i++) {
      const h = Math.min(42, 4 + Math.abs(samples[i*12] - 128)*1.6);
      ctx.fillRect(i*6, 22-h/2, 3, h);
    }
    recording.frame = requestAnimationFrame(draw);
  }
  draw();
}

export function cancelVoice() {
  waiting = null;
  if (active) {
    const prev = active;
    active = null;
    if (prev.recorder.state !== "inactive") prev.recorder.stop();
    release(prev);
  }
}

export function finishVoice() {
  if (!active || active.recorder.state === "inactive") return;
  active.send = true;
  active.recorder.stop();
}

export function resumeVoice() {
  if (active?.recorder.state !== "paused" || active.limit) return false;
  active.stream.getTracks().forEach(track => track.enabled = true);
  active.start = active.lastSound = performance.now();
  active.recorder.resume();
  return true;
}

export async function startVoice(onStart, paused, submit, failed) {
  stopSpeech();
  const attempt = waiting = {};
  let stream;
  try {
    const mimeType = "audio/webm;codecs=opus";
    if (!window.MediaRecorder?.isTypeSupported(mimeType)) throw Error();
    stream = await navigator.mediaDevices.getUserMedia({audio:true});
    if (waiting !== attempt) {
      stream.getTracks().forEach(t => t.stop());
      return;
    }
    const recorder = new MediaRecorder(stream, {mimeType});
    const record = active = {recorder, stream, paused};
    const chunks = [];
    recorder.ondataavailable = e => chunks.push(e.data);
    recorder.onerror = () => {
      if (record === active) {
        cancelVoice();
        failed();
      }
    };
    recorder.onstop = () => {
      if (record !== active) return;
      active = null;
      release(record);
      if (!record.send) return failed();
      submit(new Blob(chunks,{type:mimeType}));
    };
    recorder.start();
    onStart();
    waveform(record);
  } catch {
    stream?.getTracks().forEach(t => t.stop());
    if (waiting === attempt) {
      cancelVoice();
      failed();
    }
  }
}
