// Records one spoken message, shows which microphone is used, and stops by itself when the speaker has finished.

import { $, h } from "./common.js";

const TICK = 100;       // milliseconds between two looks at the loudness
const PAUSE = 1800;     // this much quiet after speech ends the message
const PATIENCE = 12000; // give up if nobody has spoken by then
const LONGEST = 30000;

/** Record until a pause, a tap (stop) or the end of the time. Resolves to a WAV file, or to null if nobody spoke or it was cancelled. */
export async function record(signal, choose) {
  const wanted = localStorage.getItem("microphone");
  const audio = new AudioContext();
  let stream;
  try {
    const open = (audio) => navigator.mediaDevices.getUserMedia({ audio });
    stream = !wanted ? await open(true) : await open({ deviceId: { exact: wanted } }).catch((error) => {
      if (error.name === "NotAllowedError") throw error;
      return open(true);  // the chosen one is not connected now
    });
    if (signal.aborted) return null;
    await showMicrophones(stream, choose);
    const meter = audio.createAnalyser();
    audio.createMediaStreamSource(stream).connect(meter);
    const recorder = new MediaRecorder(stream), parts = [];
    recorder.ondataavailable = ({ data }) => parts.push(data);
    const finished = new Promise((done) => (recorder.onstop = done));
    recorder.start();
    const spoke = await listen(meter, signal);
    if (recorder.state !== "inactive") recorder.stop();
    await finished;
    // Silence is never sent: asked to write down silence, the AI invented an order.
    return spoke && signal.reason !== "cancel" ? await asWav(new Blob(parts, { type: recorder.mimeType })) : null;
  } finally {
    stream?.getTracks().forEach((track) => track.stop());
    audio.close();
    $("ears").hidden = true;
    $("mic").style.removeProperty("--level");
  }
}

/** Wait for the end of the message. True if somebody spoke. Speech is what is clearly louder than the quietest moment of the last 3 seconds. */
async function listen(meter, signal) {
  const samples = new Float32Array(meter.fftSize), recent = [], start = Date.now();
  let loud = 0, last = 0;
  while (!signal.aborted) {
    await new Promise((done) => setTimeout(done, TICK));
    meter.getFloatTimeDomainData(samples);
    const level = Math.sqrt(samples.reduce((sum, x) => sum + x * x, 0) / samples.length), now = Date.now();
    recent.push(level);
    if (recent.length > 3000 / TICK) recent.shift();
    if (level > Math.max(.006, 2.5 * Math.min(...recent))) { loud++; last = now; }
    const spoke = loud > 1;  // one loud moment can be a click
    $("mic").style.setProperty("--level", Math.min(1, level * 12).toFixed(2));
    if (!spoke && now - start > 3000) $("ears-text").textContent = "I hear nothing. Try another microphone:";
    if (spoke) $("ears-text").textContent = "I hear you through";
    if (now - start > (spoke ? LONGEST : PATIENCE) || (spoke && now - last > PAUSE)) break;
  }
  return loud > 1;
}

/** A laptop with earphones has several microphones, and the browser may listen to the one in your pocket. */
async function showMicrophones(stream, choose) {
  const used = stream.getAudioTracks()[0].getSettings().deviceId;
  const all = (await navigator.mediaDevices.enumerateDevices()).filter(({ kind, deviceId }) => kind === "audioinput" && deviceId !== "communications");
  $("ears-text").textContent = "Speak now. Listening through";
  $("microphones").replaceChildren(...all.map(({ deviceId, label }) => h("option", { value: deviceId, selected: deviceId === used }, label || "Microphone")));
  $("microphones").onchange = ({ target }) => {
    localStorage.setItem("microphone", target.value);
    choose();
  };
  $("ears").hidden = false;
}

/** Browsers record in different formats. The AI gets the same one from all of them: WAV, one channel, 16,000 samples a second. */
async function asWav(blob) {
  const RATE = 16000;
  const sound = await new OfflineAudioContext(1, 1, RATE).decodeAudioData(await blob.arrayBuffer());
  const samples = sound.getChannelData(0), wav = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const word = (at, text) => [...text].forEach((letter, i) => wav.setUint8(at + i, letter.charCodeAt(0)));
  word(0, "RIFF"); wav.setUint32(4, 36 + samples.length * 2, true); word(8, "WAVEfmt ");
  wav.setUint32(16, 16, true); wav.setUint16(20, 1, true); wav.setUint16(22, 1, true); wav.setUint32(24, RATE, true);
  wav.setUint32(28, RATE * 2, true); wav.setUint16(32, 2, true); wav.setUint16(34, 16, true);
  word(36, "data"); wav.setUint32(40, samples.length * 2, true);
  samples.forEach((x, i) => wav.setInt16(44 + i * 2, Math.max(-1, Math.min(1, x)) * 32767, true));
  return new Blob([wav], { type: "audio/wav" });
}
