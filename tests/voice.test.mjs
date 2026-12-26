import assert from "node:assert/strict";
import test from "node:test";

test("silence pauses locally, resume preserves the clip and send is explicit", async () => {
  let now = 0, tick, level = 0, sends = 0;
  const pauses = [];
  const track = {enabled:true, stop(){ this.stopped=true; }};
  const stream = {getTracks:()=>[track]};
  const g = globalThis;
  g.window = g;
  g.performance = {now:()=>now};
  g.setInterval = fn => {tick=fn;};
  g.requestAnimationFrame = g.cancelAnimationFrame = () => {};
  g.document = {getElementById:()=>({getContext:()=>({clearRect(){},fillRect(){}})})};
  navigator.mediaDevices = {getUserMedia:async()=>stream};
  g.MediaRecorder = class {
    constructor(){ g.recorder=this; }
    static isTypeSupported(){return true;}
    start(){this.state="recording";}
    resume(){this.start();}
    pause(){this.state="paused";}
    stop(){this.state="inactive";this.onstop();}
  };
  g.AudioContext = class {
    createAnalyser(){return {getByteTimeDomainData(){},getFloatTimeDomainData(a){a.fill(level);}};}
    createMediaStreamSource(){return {connect(){}};}
    async close(){}
  };
  const voice = await import("../app/static/voice.js");
  const start = () => voice.startVoice(()=>{}, limit=>pauses.push(limit), ()=>sends++, assert.fail);
  await start();
  now=4900; tick();
  assert.deepEqual(pauses,[]);
  now=5000; tick();
  assert.equal(track.enabled,false);
  assert.equal(sends,0);
  now=60000;
  assert.ok(voice.resumeVoice());
  assert.equal(track.enabled,true);
  level=0.1;
  for (let i=0;i<300;i++){now+=100;tick();}
  assert.deepEqual(pauses,[false]);
  level=0;
  now+=5000; tick();
  assert.deepEqual(pauses,[false,false]);
  voice.finishVoice();
  voice.finishVoice();
  assert.equal(sends,1);
  assert.ok(track.stopped);
  await start();
  level=0.1;
  now+=120000; tick();
  assert.deepEqual(pauses,[false,false,true]);
  assert.equal(voice.resumeVoice(),false);
  voice.cancelVoice();
  assert.equal(sends,1);
  let failures=0;
  await voice.startVoice(()=>{}, assert.fail, ()=>sends++, ()=>failures++);
  g.recorder.stop(); // A disconnected microphone can end a stream without Send.
  assert.equal(sends,1);
  assert.equal(failures,1);
});

test("stop and replay ignore late cancellation events and never overlap", async () => {
  const clips = [], errors = [], labels = [];
  let stops = 0;
  globalThis.window = globalThis;
  globalThis.speechSynthesis = {
    getVoices:()=>[{localService:true,lang:"en-US"}],
    speak:clip=>clips.push(clip),
    cancel:()=>stops++
  };
  globalThis.SpeechSynthesisUtterance = class {
    constructor(text){ this.text=text; }
  };
  const voice = await import("../app/static/voice.js?playback");
  const button = {};
  const play = () => voice.listen("A single answer.",button,
    label=>labels.push(label), msg=>{if(msg) errors.push(msg);});
  play();
  play();
  play();
  clips[0].onerror({type:"error"});
  assert.equal(stops,1);
  assert.deepEqual(clips.map(x=>x.text),["A single answer.","A single answer."]);
  assert.deepEqual(labels,["Stop","Replay","Stop"]);
  clips[1].onend({type:"end"});
  assert.equal(labels.at(-1),"Replay");
  assert.deepEqual(errors,[]);
});
