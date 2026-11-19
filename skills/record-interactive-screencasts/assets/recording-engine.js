/* Codec negotiation must survive asynchronous start/encoder failures. */
const FilmRecorderEngine=(()=>{
  const abortError=()=>new DOMException('Recording cancelled','AbortError');
  function session(stream,options={}, {Recorder=MediaRecorder}={}){
    const recorder=new Recorder(stream,options),chunks=[];
    let failure=null,hasStopped=false,started=false,chunkMime='';
    let stopResolve;
    const stopped=new Promise(resolve=>{stopResolve=resolve;});
    const finish=()=>{hasStopped=true;stopResolve();};
    recorder.ondataavailable=e=>{if(e.data?.size){chunks.push(e.data);chunkMime||=e.data.type||'';}};
    recorder.onerror=e=>{failure=e.error||new Error('Video encoder failed');};
    recorder.onstop=finish;
    return {
      recorder,chunks,options,
      get error(){return failure;},
      get mime(){return recorder.mimeType||chunkMime||options.mimeType||'application/octet-stream';},
      start(){if(started||hasStopped)throw new Error('Create a new recording session for each take');recorder.start(250);started=true;},
      async stop(timeoutMs=6000,{allowPartial=false}={}){
        if(!hasStopped){
          if(recorder.state!=='inactive'){try{recorder.stop();}catch(e){failure||=e;finish();}}
          else if(!started)finish();
        }
        let timer;
        try{
          await Promise.race([stopped,new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('Browser did not finish encoding the video')),timeoutMs);})]);
        }catch(e){failure||=e;throw e;}
        finally{clearTimeout(timer);}
        if(failure&&!allowPartial)throw failure;
        if(!chunks.some(chunk=>chunk.size>0))throw new Error('Recording produced no media data');
        return chunks;
      },
      abandon(){recorder.ondataavailable=null;recorder.onerror=null;recorder.onstop=null;if(recorder.state!=='inactive'){try{recorder.stop();}catch{}}finish();}
    };
  }
  async function choose(stream,{bitrate=60000000,signal,onAttempt=()=>{},Recorder=MediaRecorder,probeMs=650}={}){
    if(!Number.isFinite(bitrate)||bitrate<=0)throw new RangeError('Choose a positive finite video bitrate');
    const videoTrack=stream.getVideoTracks()[0];
    if(!videoTrack)throw new Error('The recording stream has no video track');
    if('contentHint' in videoTrack)videoTrack.contentHint='detail';
    // Let the browser choose a profile/level suitable for the capture dimensions.
    const formats=['video/mp4;codecs=avc1,mp4a.40.2','video/mp4','video/webm;codecs=vp9,opus','video/webm;codecs=vp8,opus','video/webm'];
    // Retain the caller-selected bitrate across codecs. The caller can choose
    // a different target to suit the recording task and available resources.
    const quality={videoBitsPerSecond:Math.round(bitrate),audioBitsPerSecond:256000};
    const candidates=formats.map(mimeType=>({mimeType,...quality}));
    candidates.push({...quality});
    const errors=[];
    for(const options of candidates){
      if(signal?.aborted)throw abortError();
      if(options.mimeType&&!Recorder.isTypeSupported(options.mimeType))continue;
      if(stream.getVideoTracks()[0]?.readyState==='ended')throw new Error('The shared video track has ended');
      onAttempt(options);
      let test;
      const onAbort=()=>test?.abandon();
      try{
        test=session(stream,options,{Recorder});signal?.addEventListener('abort',onAbort,{once:true});
        test.start();
        // An encoder can accept start(), then fail on its first actual frame.
        // Trial bytes are discarded; the final recording starts from a fresh muxer.
        await new Promise((resolve,reject)=>{
          let timer;
          const done=()=>{signal?.removeEventListener('abort',cancel);resolve();};
          const cancel=()=>{clearTimeout(timer);signal?.removeEventListener('abort',cancel);reject(abortError());};
          timer=setTimeout(done,probeMs);
          signal?.addEventListener('abort',cancel,{once:true});
          if(signal?.aborted)cancel();
        });
        if(signal?.aborted)throw abortError();
        await test.stop();
        if(signal?.aborted)throw abortError();
        if(test.error)throw test.error;
        if(test.chunks.reduce((n,b)=>n+b.size,0)<512)throw new Error('Encoder produced no video');
        return options;
      }catch(e){
        if(signal?.aborted)throw abortError();
        errors.push(`${options.mimeType||'browser default'}: ${e.name||'Error'}: ${e.message}`);
      }finally{signal?.removeEventListener('abort',onAbort);test?.abandon();}
    }
    throw new Error('Could not start recording with the selected settings. '+errors.join(' | '));
  }
  return {session,choose};
})();
