import { useEffect, useRef, useState } from "react";

/**
 * Whether a line-clamped element has more than it shows, so that a "Show more" is offered only
 * when it does something. Where nothing is laid out (a closed section, a test), `guess` stands.
 */
export function useClipped<E extends HTMLElement>(open: boolean, guess: boolean) {
  const ref = useRef<E>(null);
  const [clipped, setClipped] = useState(guess);
  useEffect(() => {
    const at = ref.current;
    // Open, nothing is cut: what was measured closed still holds.
    if (!at || open) return;
    const measure = () => {
      if (at.clientHeight > 0) setClipped(at.scrollHeight > at.clientHeight + 1);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(measure);
    watch.observe(at);
    return () => watch.disconnect();
  }, [open]);
  return [ref, clipped] as const;
}
