// Streamlit's virtualized selectbox retains its scroll offset when filtering.
// Only reset location fields on text input; leave manual navigation untouched.
export function installScrollReset(doc, labels, api = globalThis, resetWindowMs = 250) {
  const allowed = new Set(labels);
  const queries = new WeakMap();
  let pending = null;
  let timer;
  let frame;
  const stop = () => {
    pending = null;
    api.clearTimeout(timer);
    api.cancelAnimationFrame(frame);
  };
  const reset = () => {
    if (!pending || doc.activeElement !== pending) return;
    const list = doc.getElementById(pending.getAttribute("aria-controls"));
    if (list && list.scrollTop !== 0) list.scrollTop = 0;
  };
  const onInput = ({ target }) => {
    if (target.getAttribute?.("role") !== "combobox" ||
        !allowed.has(target.getAttribute("aria-label"))) return;
    if (queries.get(target) === target.value) return;
    queries.set(target, target.value);
    stop();
    pending = target;
    reset();
    frame = api.requestAnimationFrame(() => { reset(); frame = api.requestAnimationFrame(reset); });
    timer = api.setTimeout(stop, resetWindowMs);
  };
  const onKey = ({ key }) => {
    if (["ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown", "Escape", "Tab"].includes(key)) stop();
  };
  const observer = new api.MutationObserver(reset);
  observer.observe(doc.body, { childList: true, subtree: true });
  doc.addEventListener("input", onInput, true);
  doc.addEventListener("keydown", onKey, true);
  doc.addEventListener("wheel", stop, { capture: true, passive: true });
  doc.addEventListener("pointerdown", stop, true);
  return () => {
    stop();
    observer.disconnect();
    doc.removeEventListener("input", onInput, true);
    doc.removeEventListener("keydown", onKey, true);
    doc.removeEventListener("wheel", stop, true);
    doc.removeEventListener("pointerdown", stop, true);
  };
}

export default function(component) {
  return installScrollReset(document, component.data.labels, globalThis, component.data.resetWindowMs);
}
