// Animated "do this" head for guided capture: a small cartoon face that keeps acting out the movement wanted —
// turn left / right, chin up / down, or (looking straight) a calm blink. Pure SVG + CSS keyframes (`.hd-*` in
// styles.css): no animation file to load, it follows the theme tokens, and prefers-reduced-motion shows the pose
// still. Drawn as a mirror, like the video: "turn to your left" moves the face to the screen's left.

const ARROW_DEG = { right: 0, down: 90, left: 180, up: -90 };
const CHEV = '<path d="M17,-4 L21,0 L17,4"/><path d="M12.5,-4 L16.5,0 L12.5,4"/>';

/** SVG markup of the head acting out `hint` (center | left | right | up | down). */
export function headDemo(hint = 'center') {
  const h = ARROW_DEG[hint] === undefined ? 'center' : hint;
  return `<svg class="hd hd-${h}" viewBox="-24 -24 48 48" aria-hidden="true" focusable="false">
    <g class="hd-head">
      <ellipse class="hd-ear hd-ear-l" cx="-12.6" cy="1.5" rx="2.4" ry="4"/>
      <ellipse class="hd-ear hd-ear-r" cx="12.6" cy="1.5" rx="2.4" ry="4"/>
      <ellipse class="hd-face" rx="12.5" ry="15.5"/>
      <path class="hd-hair" d="M-12.4,-3 C-13.5,-17.5 13.5,-17.5 12.4,-3 C8,-10.5 -8,-10.5 -12.4,-3 Z"/>
      <g class="hd-feat">
        <ellipse class="hd-eye" cx="-4.4" cy="-0.5" rx="1.4" ry="1.8"/>
        <ellipse class="hd-eye" cx="4.4" cy="-0.5" rx="1.4" ry="1.8"/>
        <path class="hd-nose" d="M0,1 L-1.4,5.2 L0.6,5.6"/>
        <path class="hd-mouth" d="M-3.4,9 Q0,11.2 3.4,9"/>
      </g>
    </g>
    ${h === 'center' ? '' : `<g class="hd-arrow" transform="rotate(${ARROW_DEG[h]})">${CHEV}</g>`}
  </svg>`;
}
