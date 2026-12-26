// Ref callback: a wide table is a keyboard tab stop only while it actually scrolls.
// Both the box and its content are observed, so window resizes and content-width changes are picked up.
export function focusWhenScrollable(node) {
  if (!node) return undefined;
  const update = () => {
    if (node.scrollWidth > node.clientWidth) node.setAttribute("tabindex", "0");
    else node.removeAttribute("tabindex");
  };
  update();
  if (typeof ResizeObserver === "undefined") return undefined;
  const observer = new ResizeObserver(update);
  observer.observe(node);
  if (node.firstElementChild) observer.observe(node.firstElementChild);
  return () => observer.disconnect();
}
