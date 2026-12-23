// The whistle of a pressure cooker, made in the browser. Silent until someone switches the sound on.

let audio, on = localStorage.getItem("sound") === "on";
export const soundIsOn = () => on;

export function switchSound() {
  on = !on;
  localStorage.setItem("sound", on ? "on" : "off");
  whistle();
}

/** Hissing steam (filtered noise) with two high tones on top that rise and fall. */
export function whistle(seconds = .55) {
  if (!on) return;
  audio ??= new AudioContext();
  const start = audio.currentTime, end = start + seconds;
  const volume = audio.createGain();
  volume.connect(audio.destination);
  volume.gain.setValueAtTime(.0001, start);
  volume.gain.exponentialRampToValueAtTime(.11, start + .07);
  volume.gain.setValueAtTime(.11, end - .16);
  volume.gain.exponentialRampToValueAtTime(.0001, end);

  const hiss = audio.createBufferSource(), filter = audio.createBiquadFilter();
  hiss.buffer = audio.createBuffer(1, audio.sampleRate * seconds, audio.sampleRate);
  hiss.buffer.getChannelData(0).forEach((_, i, samples) => (samples[i] = Math.random() * 2 - 1));
  Object.assign(filter, { type: "bandpass" });
  filter.frequency.value = 4200;
  hiss.connect(filter).connect(volume);
  hiss.start(start);

  for (const pitch of [2280, 2350]) {
    const tone = audio.createOscillator(), soft = audio.createGain();
    soft.gain.value = .22;
    tone.frequency.setValueAtTime(pitch * .8, start);
    tone.frequency.exponentialRampToValueAtTime(pitch, start + .12);
    tone.frequency.setValueAtTime(pitch, end - .16);
    tone.frequency.exponentialRampToValueAtTime(pitch * .7, end);
    tone.connect(soft).connect(volume);
    tone.start(start);
    tone.stop(end);
  }
}
