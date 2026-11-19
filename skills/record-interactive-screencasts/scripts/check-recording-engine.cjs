// Run with Node.js. These tests cover lifecycle logic, not browser permission UI.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const Engine=vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../assets/recording-engine.js'),'utf8')+'\nFilmRecorderEngine;',{
  setTimeout,clearTimeout,DOMException,Error,RangeError
});
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const track=()=>({readyState:'live',contentHint:'',stop(){throw new Error('A codec probe must not stop the shared track');}});
const stream=video=>({getVideoTracks:()=>video?[video]:[]});
function mockRecorder(behavior=()=>({}),supported=()=>true){
  const attempts=[];
  class Recorder{
    static isTypeSupported(mime){return supported(mime);}
    constructor(input,options){
      this.options=options;this.input=input;this.state='inactive';
      this.behavior=behavior(options,attempts.length);attempts.push(this);
      if(this.behavior.constructError)throw new Error('Constructor rejected codec');
      this.mimeType=this.behavior.unknownMime?'':options.mimeType||'video/webm';
    }
    data(){if(!this.behavior.empty)this.ondataavailable?.({data:new Blob([new Uint8Array(1024)],{type:this.behavior.chunkMime||this.mimeType||'video/webm'})});}
    start(){
      if(this.behavior.startError)throw new Error('Synchronous encoder start failure');
      this.state='recording';
      if(this.behavior.asyncError)setTimeout(()=>{
        this.state='inactive';this.onerror?.({error:new Error('Asynchronous encoder failure')});
        if(this.behavior.partial)this.data();
        this.onstop?.();
      },1);
    }
    stop(){
      this.state='inactive';
      if(this.behavior.neverStops)return;
      setTimeout(()=>{this.data();this.onstop?.();},this.behavior.finalDelay||1);
    }
  }
  Recorder.attempts=attempts;return Recorder;
}

test('Generic MP4 keeps the caller-selected bitrate when an explicit codec string is unavailable',async()=>{
  const video=track(),Recorder=mockRecorder(()=>({}),mime=>mime==='video/mp4');
  const options=await Engine.choose(stream(video),{Recorder,bitrate:120000000,probeMs:1});
  assert.equal(options.mimeType,'video/mp4');assert.equal(options.videoBitsPerSecond,120000000);
  assert.equal(video.contentHint,'detail');assert.equal(video.readyState,'live');
});
test('Asynchronous MP4 failure falls back to WebM without reducing bitrate',async()=>{
  const Recorder=mockRecorder(o=>({asyncError:o.mimeType?.startsWith('video/mp4')}));
  const options=await Engine.choose(stream(track()),{Recorder,bitrate:100000000,probeMs:4});
  assert.equal(options.mimeType,'video/webm;codecs=vp9,opus');assert.equal(options.videoBitsPerSecond,100000000);
});
test('Synchronous encoder failure also falls back without leaking a session',async()=>{
  const Recorder=mockRecorder(o=>({startError:o.mimeType?.startsWith('video/mp4')}));
  const options=await Engine.choose(stream(track()),{Recorder,probeMs:1});
  assert.ok(options.mimeType.startsWith('video/webm'));
  assert.ok(Recorder.attempts.every(r=>r.state==='inactive'));
});
test('Unsupported caller-selected settings are reported without implicit retargeting',async()=>{
  const Recorder=mockRecorder(o=>({startError:o.videoBitsPerSecond>32000000}));
  await assert.rejects(Engine.choose(stream(track()),{Recorder,bitrate:120000000,probeMs:1}),/with the selected settings/);
  assert.equal(Recorder.attempts.every(r=>r.options.videoBitsPerSecond===120000000),true);
});
test('Browser-default format also retains the caller-selected bitrate',async()=>{
  const Recorder=mockRecorder(()=>({}),()=>false);
  const options=await Engine.choose(stream(track()),{Recorder,bitrate:120000000,probeMs:1});
  assert.equal(options.videoBitsPerSecond,120000000);
  assert.equal(options.mimeType,undefined);
});
test('Final data are awaited, and each new take uses a fresh recorder',async()=>{
  const Recorder=mockRecorder(()=>({finalDelay:12}));
  const s=Engine.session(stream(track()),{mimeType:'video/mp4'},{Recorder});s.start();
  const stopping=s.stop();assert.equal(s.chunks.length,0);
  const chunks=await stopping;assert.equal(chunks.length,1);assert.equal(chunks[0].size,1024);
  assert.throws(()=>s.start(),/new recording session/);
});
test('Empty output and failed output cannot be reported as a successful recording',async()=>{
  const Empty=mockRecorder(()=>({empty:true}));
  const empty=Engine.session(stream(track()),{},{Recorder:Empty});empty.start();
  await assert.rejects(empty.stop(),/no media data/);
  const Broken=mockRecorder(()=>({asyncError:true,partial:true}));
  const broken=Engine.session(stream(track()),{},{Recorder:Broken});broken.start();await wait(5);
  await assert.rejects(broken.stop(),/Asynchronous encoder failure/);
  const partial=await broken.stop(20,{allowPartial:true});
  assert.ok(partial.length>0);assert.match(broken.error.message,/encoder failure/);
});
test('Use the emitted container type instead of guessing WebM',async()=>{
  const Recorder=mockRecorder(()=>({unknownMime:true,chunkMime:'video/mp4'}));
  const s=Engine.session(stream(track()),{},{Recorder});s.start();await s.stop();
  assert.equal(s.mime,'video/mp4');
});
test('Missing video, ended capture and invalid bitrate are rejected',async()=>{
  const Recorder=mockRecorder();
  await assert.rejects(Engine.choose(stream(null),{Recorder}),/no video track/);
  await assert.rejects(Engine.choose(stream({...track(),readyState:'ended'}),{Recorder}),/track has ended/);
  await assert.rejects(Engine.choose(stream(track()),{Recorder,bitrate:NaN}),/positive finite/);
});
test('Abort interrupts the probe without stopping the source track',async()=>{
  const controller=new AbortController(),video=track(),Recorder=mockRecorder();
  const choosing=Engine.choose(stream(video),{Recorder,probeMs:5000,signal:controller.signal});
  await wait(5);controller.abort();
  await assert.rejects(choosing,e=>e.name==='AbortError');
  assert.equal(video.readyState,'live');assert.equal(Recorder.attempts[0].state,'inactive');
});
test('A browser that never emits stop has a bounded finalization failure',async()=>{
  const Recorder=mockRecorder(()=>({neverStops:true}));
  const s=Engine.session(stream(track()),{},{Recorder});s.start();
  await assert.rejects(s.stop(8),/did not finish encoding/);
  assert.match(s.error.message,/did not finish encoding/);s.abandon();
});

// Cancel while stop() is flushing, after the probe has already emitted data.
test('Abort during probe finalization must not return a successful codec',async()=>{
  const controller=new AbortController(),video=track();
  const Base=mockRecorder(()=>({finalDelay:25}));
  class Recorder extends Base{
    start(){super.start();this.data();}
    stop(){super.stop();setTimeout(()=>controller.abort(),1);}
  }
  await assert.rejects(Engine.choose(stream(video),{Recorder,probeMs:1,signal:controller.signal}),e=>e.name==='AbortError');
  assert.equal(video.readyState,'live');
});
