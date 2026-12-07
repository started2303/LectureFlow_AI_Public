import {put} from './db.js';
import {readExport} from './exports.js';
let recorder, stream, audio, timer, cancelled = false, sequence = 0, pending = Promise.resolve();
function cleanup() { clearTimeout(timer); stream?.getTracks().forEach(t => t.stop()); audio?.close(); }
async function start(m) {
  if (recorder?.state === 'recording') throw new Error('Already recording');
  cancelled = false; sequence = 0; pending = Promise.resolve();
  // Mandatory tab source: no microphone request or fallback is possible.
  stream = await navigator.mediaDevices.getUserMedia({audio: {mandatory: {chromeMediaSource: 'tab', chromeMediaSourceId: m.streamId}}, video: false});
  try {
    audio = new AudioContext(); audio.createMediaStreamSource(stream).connect(audio.destination); await audio.resume();
    recorder = new MediaRecorder(stream, {mimeType: 'audio/webm;codecs=opus', audioBitsPerSecond: 96000});
    let size = 0;
    recorder.ondataavailable = event => {
      if (!event.data.size || cancelled) return;
      size += event.data.size; const key = sequence++;
      pending = pending.then(() => put(key, event.data));
      pending.catch(() => { cancelled = true; if (recorder.state === 'recording') recorder.stop(); });
      if (size > m.maxBytes - 1024 * 1024 && recorder.state === 'recording') recorder.stop();
    };
    recorder.onstop = async () => {
      cleanup();
      try { await pending; if (!cancelled) await chrome.runtime.sendMessage({type: 'recorded', key: m.key}); } catch {}
    };
    stream.getAudioTracks()[0].onended = () => { if (recorder.state === 'recording') recorder.stop(); };
    recorder.start(1000); timer = setTimeout(() => recorder.stop(), m.maxSeconds * 1000);
  } catch (e) { cleanup(); throw e; }
}
chrome.runtime.onMessage.addListener((m, sender, reply) => {
  if (m.target !== 'recorder' || sender.id !== chrome.runtime.id) return;
  (async () => {
    if (m.type === 'status') return {ok: true, recording: recorder?.state === 'recording'};
    if (m.type === 'start') await start(m);
    if (m.type === 'stop' || m.type === 'cancel') {
      cancelled = m.type === 'cancel';
      if (recorder?.state === 'recording') recorder.stop();
      if (cancelled) { cleanup(); await pending.catch(() => {}); }
    }
    if (m.type === 'export-url') {
      const url = URL.createObjectURL(await readExport());
      setTimeout(() => URL.revokeObjectURL(url), 300000); return {ok: true, url};
    }
    return {ok: true};
  })().then(reply).catch(() => reply({ok: false})); return true;
});
