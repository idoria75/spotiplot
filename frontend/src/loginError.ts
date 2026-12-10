/** A failed login comes back as "/?login_error=...": read it once, then show the Status page. */
export const LOGIN_ERROR = new URLSearchParams(window.location.search).get("login_error");
if (LOGIN_ERROR !== null) window.history.replaceState(null, "", "/#/status");
