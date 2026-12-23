// Genie's body: steam, drawn by the graphics chip. One small program (a "shader"), no library.
// It runs once for every pixel and answers two questions: how thick is the steam here, and how does the light fall on it?

const EVERY_PIXEL = `#version 300 es
in vec2 corner;
out vec2 uv;
void main() { uv = corner * .5 + .5; gl_Position = vec4(corner, 0., 1.); }`;

const STEAM = `#version 300 es
precision highp float;
in vec2 uv;
out vec4 color;
uniform vec2 area;                 // size of the picture in Genie's own units. The whistle is at the bottom centre
uniform float time, rise, jet, heat; // rise: 0 inside the cooker, 1 fully out. jet: a blowing whistle. heat: too much chilli
uniform vec2 head, left, right;    // his head and his hands
uniform vec3 page;                 // colour of the page, for the shadows

// ---- noise: random numbers that change smoothly, for the restless edge of steam ----
float random(vec2 p) { p = fract(p * vec2(127.31, 311.73)); p += dot(p, p + 41.17); return fract(p.x * p.y); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3. - 2. * f);
  return mix(mix(random(i), random(i + vec2(1, 0)), f.x), mix(random(i + vec2(0, 1)), random(i + vec2(1, 1)), f.x), f.y);
}
float cloud(vec2 p) { return noise(p) * .53 + noise(p * 2.03 + 7.1) * .27 + noise(p * 4.1 + 3.7) * .14 + noise(p * 8.3 + 1.9) * .06; }

// ---- shape: everything is made of soft puffs, and their sum is the thickness ----
float puff(vec2 p, vec2 center, float r) { vec2 d = (p - center) / max(r, .001); return exp(-2.1 * dot(d, d)); }
float rod(vec2 p, vec2 a, vec2 b, float r) {  // a puff stretched from a to b
  vec2 l = b - a;
  return puff(p, a + l * clamp(dot(p - a, l) / max(dot(l, l), .0001), 0., 1.), r);
}

float body(vec2 p) {
  float f = 0.;
  for (int i = 0; i < 13; i++) {              // tail: thin at the whistle, swaying
    float a = float(i) / 12., sway = sin(a * 6.2 - time * 1.7) * .085 * sin(a * 3.14) + head.x * a * .5;
    f += puff(p, vec2(sway, a * .50 * rise), mix(.040, .125, a * a) * (.3 + .7 * rise)) * mix(.62, .50, a);
  }
  f += .80 * puff(p, vec2(head.x * .6, .53 * rise), .185 * rise);
  vec2 h = vec2(head.x, head.y * rise);
  f += 1.25 * puff(p, h, .275 * rise);
  for (int i = 0; i < 8; i++) {               // a cloud of hair and beard
    float a = float(i) * .785 + .4 + sin(time * .35 + float(i)) * .10;
    f += .50 * puff(p, h + vec2(cos(a) * 1.05, sin(a) * .86) * .235 * rise, (.105 + .018 * sin(time * .9 + float(i) * 2.)) * rise);
  }
  return f;
}
float arm(vec2 p, vec2 hand, float side) {
  vec2 shoulder = vec2(side * .12 + head.x * .5, .57 * rise), h = vec2(hand.x, hand.y * rise);
  vec2 elbow = mix(shoulder, h, .5) + vec2(side * .02, -.075) * rise;
  return 1.05 * puff(p, h, .10 * rise) + .55 * puff(p, h + vec2(side * -.012, .062) * rise, .062 * rise)
    + .72 * max(rod(p, shoulder, elbow, .056 * rise), rod(p, elbow, h, .050 * rise));
}
float arms(vec2 p) { return arm(p, left, -1.) + arm(p, right, 1.); }
float ripple(vec2 p) { return .24 * (cloud(p * 5.2 + vec2(0, -time * .8)) - .5); }

// ---- light: from the top left, with shadows in the colour of the page ----
vec4 lit(float f, vec2 slope, float strength) {
  vec3 n = normalize(vec3(-slope * .17, 1.));
  float light = dot(n, normalize(vec3(-.42, .78, .60))) * .60 + .40;
  vec3 c = mix(mix(vec3(.94, .92, .97), page, .46), vec3(1.), smoothstep(.10, .84, light));
  c += page * .30 * pow(1. - n.z, 2.) * step(n.y, 0.);
  c = mix(c, vec3(1., .30, .16), heat * .62 * smoothstep(.2, 1., f));
  return vec4(c, smoothstep(.17, .52, f) * strength);
}

void main() {
  vec2 p = vec2((uv.x - .5) * area.x, uv.y * area.y - .02), dx = vec2(.007, 0), dy = dx.yx;
  vec2 q = p + .034 * (vec2(cloud(p * 4. + vec2(0, -time)), cloud(p * 4. + vec2(9, -time))) - .5);
  vec4 c = vec4(0);

  if (rise > .02) {
    float r = ripple(q), rx = ripple(q + dx) - r, ry = ripple(q + dy) - r;
    float b = body(q), a = arms(q);
    c = lit(b + r * smoothstep(.02, .5, b), vec2(body(q + dx) - b + rx, body(q + dy) - b + ry) / dx.x, mix(.72, .985, smoothstep(0., .3, p.y)));
    c.rgb = mix(c.rgb, mix(vec3(.9), page, .5), .55 * puff(p, vec2(head.x, (head.y + .235) * rise), .10));      // shadow of the hat
    c.rgb = mix(c.rgb, mix(vec3(.86), page, .62), .75 * smoothstep(.12, .62, arms(q + vec2(-.012, .035))));     // shadow of the arms
    vec4 front = lit(a + r * .6 * smoothstep(.02, .5, a), vec2(arms(q + dx) - a + rx * .6, arms(q + dy) - a + ry * .6) / dx.x, .97);
    c = vec4(mix(c.rgb, front.rgb, front.a), max(c.a, front.a));
  }

  // loose steam around him, and the jet of a whistle
  float cone = exp(-pow(p.x / (.05 + p.y * .28), 2.) * 1.6) * smoothstep(1.35, .1, p.y);
  float loose = smoothstep(.48, .86, cloud(vec2(p.x * 7. + sin(p.y * 6. - time) * .5, p.y * 3.2 - time * 1.1))) * cone * .25;
  float spray = exp(-pow(p.x / (.03 + p.y * .42), 2.)) * smoothstep(1.1 * jet + .05, 0., p.y);
  loose = max(loose, jet * smoothstep(.25, .75, cloud(vec2(p.x * 9., p.y * 5. - time * 7.)) + spray * .35) * spray);
  float alpha = max(c.a, loose);
  color = vec4(mix(vec3(1.), c.rgb, c.a / max(alpha, .001)) * alpha, alpha);
}`;

export const AREA = { width: 1.3, height: 1.5 };

/** Prepares the canvas. Returns a function that draws one frame, or null if this browser cannot do it. */
export function steam(canvas) {
  const gl = canvas.getContext("webgl2", { antialias: false, powerPreference: "low-power" });
  if (!gl) return null;
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, EVERY_PIXEL], [gl.FRAGMENT_SHADER, STEAM]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);  // one triangle that covers it all
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

  const place = Object.fromEntries(["area", "time", "rise", "jet", "heat", "head", "left", "right", "page"].map((name) => [name, gl.getUniformLocation(program, name)]));
  return (values) => {
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.uniform2f(place.area, AREA.width, AREA.height);
    for (const [name, value] of Object.entries(values)) gl[`uniform${value.length ?? 1}f`](place[name], ...[value].flat());
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };
}
