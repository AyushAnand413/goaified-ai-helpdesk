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
  clearTimeout(recording.timeout);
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
  const start = performance.now();
  function draw() {
    if (recording !== active) return;
    const elapsed = Math.floor((performance.now() - start) / 1000);
    $("duration").textContent = "0:" + String(elapsed).padStart(2,"0");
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
    if (prev.recorder.state === "recording") prev.recorder.stop();
    release(prev);
  }
}

export function finishVoice() {
  if (active?.recorder.state === "recording") active.recorder.stop();
}

export async function startVoice(onStart, submit, failed) {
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
    const record = active = {recorder, stream};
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
      submit(new Blob(chunks,{type:mimeType}));
    };
    recorder.start();
    onStart();
    record.timeout = setTimeout(finishVoice,19500);
    waveform(record);
  } catch {
    stream?.getTracks().forEach(t => t.stop());
    if (waiting === attempt) {
      cancelVoice();
      failed();
    }
  }
}
