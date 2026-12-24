import { useLayoutEffect, useRef } from 'react';

// Browsers keep reading an MJPEG stream after its <img> leaves the page. Only dropping src ends the request,
// which frees the viewer's slot on the server.
export function playStream(el, src) {
  el.src = src;
  return () => el.removeAttribute('src');
}

// An <img> for a live stream that stops loading when it is removed or gets another src
export default function StreamImg({ src, imgRef, ...props }) {
  const own = useRef(null);
  const ref = imgRef || own;
  useLayoutEffect(() => playStream(ref.current, src), [ref, src]);
  return <img ref={ref} {...props} />;
}
