// Runs an async action and routes every outcome to a handler, so no rejection is left unhandled.
export function settle(action, { onSuccess, onError, onDone = () => {}, fallback }) {
  new Promise((resolve) => resolve(action()))
    .then(onSuccess)
    .catch((e) => onError(typeof e?.message === "string" ? e.message : fallback))
    .finally(onDone);
}
