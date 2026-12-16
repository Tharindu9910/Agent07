// Voice, through the backend's speech services (Deepgram behind them):
// dictation streams the microphone to speech-to-text and puts the words in the
// composer; speech turns a reply into audio. The Deepgram key never reaches the
// browser. Off unless the widget is built with VITE_VOICE=on.

const SAMPLE_RATE = 16000; // what speech-to-text expects: 16 kHz mono 16-bit PCM
const FRAME_SECONDS = 0.1;
const FINISH_MS = 6000; // the server flushes the last words within 5 s
const TRY_AGAIN_LATER = 1013;
const POLICY_VIOLATION = 1008;

export const VOICE_ENABLED = import.meta.env.VITE_VOICE === 'on';

/**
 * Float samples at the microphone's rate in, 16 kHz 16-bit PCM out. Averages
 * each output sample's span of input, which is enough of a low-pass for speech,
 * and carries the remainder over so chunk edges lose nothing.
 */
export function createResampler(inputRate, outputRate = SAMPLE_RATE) {
  const ratio = inputRate / outputRate;
  let pending = new Float32Array(0);

  return (chunk) => {
    const input = new Float32Array(pending.length + chunk.length);
    input.set(pending);
    input.set(chunk, pending.length);

    const count = Math.floor(input.length / ratio);
    const out = new Int16Array(count);
    for (let i = 0; i < count; i += 1) {
      const start = Math.floor(i * ratio);
      const end = Math.max(start + 1, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end; j += 1) sum += input[Math.min(j, input.length - 1)];
      const value = Math.max(-1, Math.min(1, sum / (end - start)));
      out[i] = value < 0 ? value * 0x8000 : value * 0x7fff;
    }
    pending = input.slice(Math.floor(count * ratio));
    return out;
  };
}

// A worklet from a Blob URL keeps the widget one file. A host page whose CSP
// forbids blob: workers gets the older ScriptProcessor path instead.
const TAP = `registerProcessor('sw-mic-tap', class extends AudioWorkletProcessor {
  process(inputs) { const c = inputs[0] && inputs[0][0]; if (c) this.port.postMessage(c.slice(0)); return true; }
});`;

async function tapMicrophone(context, source, onSamples) {
  if (context.audioWorklet) {
    const url = URL.createObjectURL(new Blob([TAP], { type: 'application/javascript' }));
    try {
      await context.audioWorklet.addModule(url);
      const node = new AudioWorkletNode(context, 'sw-mic-tap', { numberOfOutputs: 0 });
      node.port.onmessage = (event) => onSamples(event.data);
      source.connect(node);
      return () => node.disconnect();
    } catch {
      // fall through
    } finally {
      URL.revokeObjectURL(url);
    }
  }
  const node = context.createScriptProcessor(4096, 1, 1);
  node.onaudioprocess = (event) => onSamples(event.inputBuffer.getChannelData(0).slice(0));
  source.connect(node);
  node.connect(context.destination); // only processed while connected; it outputs silence
  return () => node.disconnect();
}

/**
 * One dictation at a time. `onText` gets each finished phrase; `onState` gets
 * 'starting', 'listening', 'finishing' and finally 'idle'; `onError` gets
 * 'blocked' (microphone refused), 'unavailable' or 'failed'.
 */
export function createDictation({ url, getToken, onText, onState, onError }) {
  let socket = null;
  let release = () => {};
  let finishTimer;
  let active = false;

  const end = (error) => {
    if (!active) return;
    active = false;
    clearTimeout(finishTimer);
    release();
    release = () => {};
    if (socket && socket.readyState <= 1) socket.close();
    socket = null;
    if (error) onError(error);
    onState('idle');
  };

  async function start() {
    if (active) return;
    active = true;
    onState('starting');
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext) return end('unavailable');

    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (err) {
      return end(err?.name === 'NotAllowedError' ? 'blocked' : 'unavailable');
    }
    const context = new AudioContext();
    release = () => {
      stream.getTracks().forEach((track) => track.stop());
      context.close().catch(() => {});
    };
    if (!active) return end();

    let token;
    try {
      token = await getToken();
    } catch {
      return end('failed');
    }
    if (!active) return end();

    const ws = new WebSocket(url);
    socket = ws;
    ws.binaryType = 'arraybuffer';
    const resample = createResampler(context.sampleRate);
    const frame = Math.round(context.sampleRate * FRAME_SECONDS);
    let buffered = [];
    let length = 0;

    const onSamples = (samples) => {
      if (ws.readyState !== WebSocket.OPEN || !active) return;
      buffered.push(samples);
      length += samples.length;
      if (length < frame) return;
      const joined = new Float32Array(length);
      let offset = 0;
      buffered.forEach((part) => {
        joined.set(part, offset);
        offset += part.length;
      });
      buffered = [];
      length = 0;
      ws.send(resample(joined).buffer);
    };

    ws.onopen = async () => {
      if (socket !== ws) return;
      ws.send(JSON.stringify({ type: 'auth', token }));
      try {
        const stopTap = await tapMicrophone(context, context.createMediaStreamSource(stream), onSamples);
        const stopStream = release;
        release = () => {
          stopTap();
          stopStream();
        };
        if (active && socket === ws) onState('listening');
      } catch {
        end('unavailable');
      }
    };
    ws.onmessage = (event) => {
      try {
        const message = JSON.parse(event.data);
        if (message.type === 'transcript' && message.text) onText(message.text);
      } catch {
        // not ours to read
      }
    };
    ws.onclose = (event) => {
      if (socket !== ws) return;
      if (event.code === TRY_AGAIN_LATER) end('unavailable');
      else if (event.code === POLICY_VIOLATION) end('failed');
      else end(event.code === 1000 || !active ? undefined : 'failed');
    };
  }

  /** Stop recording, then wait for the last words before closing. */
  function stop() {
    if (!active) return;
    release();
    release = () => {};
    if (socket?.readyState !== WebSocket.OPEN) return end();
    onState('finishing');
    socket.send(JSON.stringify({ type: 'stop' }));
    finishTimer = setTimeout(() => end(), FINISH_MS);
  }

  return { start, stop, cancel: () => end() };
}

/** The text a reply should be read as: no markdown markers, within the server's limit. */
export function speakableText(text) {
  return text
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/^\s*[*•]\s+/gm, '')
    .replace(/::/g, ':')
    .slice(0, 1000)
    .trim();
}
