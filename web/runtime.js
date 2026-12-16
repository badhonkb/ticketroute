(() => {
  async function request(path, method = "GET", payload) {
    let response;
    try {
      response = await fetch("/api" + path, {
        method,
        credentials: "same-origin",
        headers: payload ? { "Content-Type": "application/json" } : undefined,
        body: payload ? JSON.stringify(payload) : undefined
      });
    } catch {
      throw new Error("Could not reach TicketRoute. Check your connection and try again.");
    }
    if (response.status === 204) return null;
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const message = typeof result.detail === "string" ? result.detail : "The request could not be completed.";
      throw Object.assign(new Error(message), { status: response.status });
    }
    return result;
  }

  window.TicketDesk = {
    mode: "local",
    session: () => request("/session"),
    register: profile => request("/accounts", "POST", profile),
    login: credentials => request("/session", "POST", credentials),
    logout: () => request("/session", "DELETE"),
    tickets: () => request("/tickets"),
    analytics: () => request("/analytics"),
    create: payload => request("/tickets", "POST", payload),
    update: (id, payload) => request("/tickets/" + id, "PATCH", payload)
  };
})();
