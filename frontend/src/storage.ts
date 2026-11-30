// Small conveniences kept in the browser. Storage can be blocked (private windows, strict settings),
// so every access is wrapped: the page must work without it.
//   session   sessionStorage: stays signed in on reload, gone when the tab closes
//   username  localStorage: the last username, filled in on the sign-in form

function read(store: () => Storage, key: string): string | null {
  try {
    return store().getItem(key);
  } catch {
    return null;
  }
}

function write(store: () => Storage, key: string, value: string | null) {
  try {
    if (value === null) store().removeItem(key);
    else store().setItem(key, value);
  } catch {
    /* not remembered; everything still works */
  }
}

export const saved = {
  session: () => read(() => sessionStorage, "ta_session"),
  setSession: (value: string | null) => write(() => sessionStorage, "ta_session", value),
  username: () => read(() => localStorage, "ta_username") ?? "",
  setUsername: (value: string) => write(() => localStorage, "ta_username", value),
};
