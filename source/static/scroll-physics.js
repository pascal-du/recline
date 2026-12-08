// CSS pixels / millisecond. Exponential integration is independent of frame rate.
export const DECAY_MS = 260;
const MAX_RELEASE_SPEED = 12;
const RELEASE_WINDOW_MS = 40;
const RELEASE_GRACE_MS = 24;
const MAX_PAUSE_MS = 80;

export function releaseVelocity(samples, now) {
  const last = samples.at(-1);
  if (!last) return { vx: 0, vy: 0 };
  const pause = now - last.t;
  if (pause >= MAX_PAUSE_MS) return { vx: 0, vy: 0 };

  // Focus on the end of the swipe. Fall back to the nearest usable sample
  // when frames are sparse, and skip samples too close to give a stable speed.
  const earlier = samples.filter(sample => sample.t >= last.t - 100 && sample.t <= last.t - 8);
  const first = earlier.find(sample => sample.t >= last.t - RELEASE_WINDOW_MS) ?? earlier.at(-1);
  if (!first) return { vx: 0, vy: 0 };

  const dt = last.t - first.t;
  const vx = (last.x - first.x) / dt;
  const vy = (last.y - first.y) / dt;
  const speed = Math.hypot(vx, vy);
  // Slow drags retain their old gain. Faster flicks ramp up to a stronger glide.
  const gain = 1.2 + Math.min(2.4, Math.max(0, speed - 1));
  const pauseScale = Math.min(1, (MAX_PAUSE_MS - pause) / (MAX_PAUSE_MS - RELEASE_GRACE_MS));
  const scale = Math.min(gain, MAX_RELEASE_SPEED / speed) * pauseScale;
  return { vx: vx * scale, vy: vy * scale };
}

export function decayStep(vx, vy, dt) {
  const factor = Math.exp(-dt / DECAY_MS);
  return { dx: vx * DECAY_MS * (1 - factor), dy: vy * DECAY_MS * (1 - factor), vx: vx * factor, vy: vy * factor };
}
