const $ = id => document.getElementById(id);
const queueNames = ["Active Directory", "Computer Services", "EOL", "File Services", "General Support", "O365", "Software"];
const statusNames = { review: "Needs review", assigned: "Assigned", progress: "In progress", resolved: "Resolved" };
const viewNames = { tickets: "Agent dashboard", review: "Review queue", analytics: "Support analytics", requests: "Employee dashboard" };
const service = window.TicketDesk;
const dateFormatter = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", hour: "numeric", minute: "numeric" });
const ageFormatter = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, character => entities[character]);
}

let currentAccount = null;
let tickets = [];
let view = "requests";
let selectedId = null;
let toastTimer;
let requestId;
let requestText;
let analyticsRequest = 0;

const roleLabels = { employee: "Employee", agent: "IT Support Agent" };
const reasonLabels = {
  explicit_eol: "Device retirement goes to manual review.",
  low_confidence: "Below the routing threshold. An agent can choose the queue.",
  auto_routing_disabled: "Auto-assignment is disabled.",
};
const reviewReasonNames = {
  explicit_eol: "Device retirement",
  low_confidence: "Low confidence",
  auto_routing_disabled: "Auto-assignment disabled",
  other: "Other reason",
};

function showError(element, error) {
  element.textContent = error.message || "Something went wrong. Please try again.";
  element.hidden = false;
}

function setBusy(form, busy) {
  form.dataset.busy = String(busy);
  form.querySelector('[type="submit"]').disabled = busy;
}

async function openWorkspace(account) {
  const records = await service.tickets();
  currentAccount = account;
  tickets = records;
  selectedId = null;
  $("workspace-error").hidden = true;
  navigate(account.role === "employee" ? "requests" : "tickets");
  $("page-title").focus();
}

function showLogin() {
  currentAccount = null;
  tickets = [];
  selectedId = null;
  if ($("new-dialog").open) $("new-dialog").close();
  $("toast").hidden = true;
  $("login-form").reset();
  $("login-error").hidden = true;
  $("ticket-rows").replaceChildren();
  $("detail-content").replaceChildren();
  $("analytics-view").replaceChildren();
  for (const button of demoButtons) button.setAttribute("aria-pressed", "false");
  render();
  $("login-email").focus();
}

function expired(error) {
  if (error.status !== 401) return false;
  showLogin();
  showError($("login-error"), error);
  return true;
}

async function refreshTickets() {
  if (!currentAccount) return;
  const account = currentAccount;
  const button = $("refresh-tickets");
  if (button.disabled) return;
  button.disabled = true;
  try {
    const records = await service.tickets();
    if (currentAccount === account) {
      tickets = records;
      $("workspace-error").hidden = true;
      render();
    }
  } catch (error) {
    if (currentAccount === account && !expired(error)) showError($("workspace-error"), error);
  } finally {
    button.disabled = false;
  }
}

function replaceTicket(record) {
  tickets = [record, ...tickets.filter(item => item.id !== record.id)].sort((a, b) => b.id - a.id);
}

for (const queue of queueNames) $("queue-filter").add(new Option(queue, queue));

function reference(ticket) {
  return "TK-" + ticket.id;
}

function age(at) {
  const minutes = Math.round(Math.max(0, Date.now() - at) / 60_000);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return ageFormatter.format(-minutes, "minute");
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return ageFormatter.format(-hours, "hour");
  return dateFormatter.format(at);
}

function duration(hours) {
  if (hours < 1) return Math.round(hours * 60) + " min";
  return hours.toFixed(1).replace(/\.0$/, "") + " hr";
}

function statusPill(status) {
  return '<span class="pill ' + status + '">' + statusNames[status] + "</span>";
}

function notice(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 4200);
}

function allowedTickets() {
  if (!currentAccount) return [];
  if (currentAccount.role === "employee") return tickets;
  if (view === "review") return tickets.filter(ticket => ticket.status === "review");
  return tickets;
}

function clearFilters() {
  $("search").value = "";
  $("queue-filter").value = "";
  $("status-filter").value = "";
}

function navigate(nextView) {
  if (!currentAccount) return;
  const allowed = currentAccount.role === "employee" ? ["requests"] : ["tickets", "review", "analytics"];
  if (!allowed.includes(nextView)) return;
  view = nextView;
  $("workspace-error").hidden = true;
  clearFilters();
  render();
}

function renderShell() {
  const requester = currentAccount.role === "employee";
  $("workspace-label").textContent = requester ? "Employee workspace" : "Agent workspace";
  $("actor-initials").textContent = currentAccount.name.split(/\s+/).map(word => word[0]).slice(0, 2).join("").toUpperCase();
  $("actor-name").textContent = currentAccount.name;
  $("actor-role").textContent = roleLabels[currentAccount.role];
  $("page-title").textContent = viewNames[view];
  const reviewCount = tickets.filter(ticket => ticket.status === "review").length;
  $("review-badge").textContent = reviewCount;
  $("review-badge").setAttribute("aria-label", reviewCount + " tickets needing review");
  for (const button of document.querySelectorAll("[data-view]")) {
    button.hidden = button.dataset.role !== currentAccount.role;
    button.setAttribute("aria-current", button.dataset.view === view ? "page" : "false");
  }
  $("ticket-view").hidden = view === "analytics";
  $("analytics-view").hidden = view !== "analytics";
  $("new-ticket").hidden = !requester;
  $("queue-filter-field").hidden = requester;
  $("status-filter-field").hidden = view === "review";
  $("ticket-list-title").textContent = requester ? "My ticket list" : view === "review" ? "Tickets awaiting review" : "Ticket list";
}

function metricMarkup(label, value, style, icon, state) {
  const contents = '<span class="metric-icon ' + style + '" aria-hidden="true">' + (icon === "!" ? "!" : '<span class="icon icon-' + icon + '"></span>') + '</span><span><span class="metric-name">' + label + '</span><span class="metric-value">' + value + '</span></span>';
  if (state === undefined) return '<div class="metric">' + contents + '</div>';
  const pressed = (view === "review" ? "review" : $("status-filter").value) === state;
  return '<button class="metric" type="button" data-metric="' + state + '" aria-pressed="' + pressed + '">' + contents + '</button>';
}

function renderMetrics() {
  const records = view === "requests" ? allowedTickets() : tickets;
  const count = status => records.filter(ticket => ticket.status === status).length;
  const requester = view === "requests";
  $("ticket-metrics").style.setProperty("--metric-count", requester ? 3 : 4);
  const metrics = [
    metricMarkup(requester ? "My tickets" : "All tickets", records.length, "", "list", ""),
    metricMarkup("Needs review", count("review"), "amber", "!", "review"),
    metricMarkup("In progress", count("progress"), "purple", "clock", "progress"),
    metricMarkup("Resolved", count("resolved"), "green", "check", "resolved")
  ];
  // The requester sees their own review status on each ticket.
  if (requester) metrics.splice(1, 1);
  $("ticket-metrics").innerHTML = metrics.join("");
}

function visibleTickets() {
  const query = $("search").value.trim().toLowerCase();
  const status = $("status-filter").value;
  const queue = $("queue-filter").value;
  return allowedTickets().filter(ticket => {
    const searchable = [reference(ticket), ticket.subject, ticket.description, ticket.requester].join(" ").toLowerCase();
    return (!status || ticket.status === status)
      && (!queue || ticket.queue === queue)
      && searchable.includes(query);
  });
}

function renderTicketList(visible) {
  const requester = view === "requests";
  $("ticket-rows").innerHTML = visible.map(ticket => {
    const selected = ticket.id === selectedId;
    const meta = [reference(ticket), requester ? age(ticket.openedAt) : ticket.requester].join(" · ");
    return '<tr class="' + (selected ? "selected" : "") + '"><td><button type="button" class="ticket-link" aria-controls="detail-panel" aria-pressed="' + selected + '" data-ticket="' + ticket.id + '"><span class="subject">' + escapeHtml(ticket.subject) + '</span><span class="meta">' + escapeHtml(meta) + '</span></button></td><td>' + escapeHtml(ticket.queue || "Unassigned") + '</td><td>' + statusPill(ticket.status) + '</td></tr>';
  }).join("");

  $("table-area").hidden = !visible.length;
  $("empty-list").hidden = Boolean(visible.length);
  const filtered = Boolean($("search").value || $("queue-filter").value || $("status-filter").value);
  $("clear-filters").hidden = !filtered;
  $("empty-list-message").textContent = filtered ? "No matching tickets." : view === "review" ? "No tickets need review." : "No tickets here yet.";
  $("list-count").textContent = visible.length + (visible.length === 1 ? " ticket shown" : " tickets shown");
}

function activityMarkup(events) {
  return '<section class="activity" aria-labelledby="activity-label"><h3 id="activity-label">Activity</h3><ol>' + [...events].reverse().map(event => {
    return '<li><div><p><strong>' + escapeHtml(event.title) + '</strong> <span class="meta">· ' + escapeHtml(event.actor) + ' · <time datetime="' + new Date(event.at).toISOString() + '">' + escapeHtml(age(event.at)) + '</time></span></p>' + (event.note ? "<p>" + escapeHtml(event.note) + "</p>" : "") + "</div></li>";
  }).join("") + '</ol></section>';
}

function option(value, label, selected) {
  return '<option value="' + escapeHtml(value) + '"' + (selected ? " selected" : "") + ">" + escapeHtml(label) + "</option>";
}

function agentControls(ticket) {
  const defaultStatus = ticket.status === "review" ? "assigned" : ticket.status;
  const suggested = ticket.reviewReason === "explicit_eol" ? "EOL" : ticket.suggested;
  const queueOptions = option("", "Choose queue", false) + queueNames.map(queue => option(queue, queue, queue === (ticket.queue || suggested))).join("");
  const statusOptions = Object.keys(statusNames).map(status => option(status, statusNames[status], status === defaultStatus)).join("");
  const score = Number((ticket.confidence * 100).toFixed(1));
  const reason = reasonLabels[ticket.reviewReason];
  return '<div class="suggestion"><p class="suggestion-caption">ML routing suggestion</p><div class="suggestion-line"><span>'
    + escapeHtml(ticket.suggested) + '</span><span class="confidence-score">' + score + '% confidence</span></div>'
    + '<progress aria-label="Model confidence" max="100" value="' + score + '"></progress>'
    + (reason ? '<p class="routing-reason">' + escapeHtml(reason) + '</p>' : "") + '</div>'
    + '<form class="actions-form" id="agent-form"><div class="two-fields"><div class="field-group"><label for="edit-queue">Queue</label><span class="select-wrap"><select class="field" id="edit-queue" required>' + queueOptions + '</select></span></div>'
    + '<div class="field-group"><label for="edit-status">Status</label><span class="select-wrap"><select class="field" id="edit-status">' + statusOptions + '</select></span></div></div>'
    + '<div class="field-group"><label for="update-note">Update for requester</label><textarea class="field" id="update-note" maxlength="1200" placeholder="Add a progress or resolution note"></textarea></div>'
    + '<p class="form-error" role="alert" id="agent-error" hidden></p><button class="button primary" type="submit">Save update</button></form>';
}

function renderDetail() {
  const ticket = allowedTickets().find(record => record.id === selectedId);
  $("ticket-ref").textContent = ticket ? reference(ticket) : "";
  if (!ticket) {
    $("detail-content").innerHTML = '<p class="description">Select a ticket to see its details.</p>';
    return;
  }

  const requester = view === "requests";
  const resolution = ticket.status === "resolved" && ticket.resolution
    ? '<section class="note"><h3>Resolution</h3><p>' + escapeHtml(ticket.resolution) + '</p></section>'
    : "";
  const context = requester
    ? 'Queue ' + (ticket.queue || "pending assignment")
    : ticket.requester + " · " + age(ticket.openedAt);
  $("detail-content").innerHTML = '<div class="detail-intro">' + statusPill(ticket.status)
    + '<p class="detail-subject">' + escapeHtml(ticket.subject) + '</p><p class="meta">' + escapeHtml(context)
    + '</p><p class="description">' + escapeHtml(ticket.description) + '</p></div>'
    + resolution + (requester ? "" : agentControls(ticket)) + activityMarkup(ticket.events);
}

function previewAnalytics() {
  const resolved = tickets.filter(ticket => ticket.status === "resolved");
  const timed = resolved.filter(ticket => ticket.resolvedAt != null);
  const automatic = tickets.filter(ticket => ticket.route === "auto");
  const reviews = tickets.filter(ticket => ticket.route === "review");
  const meanConfidence = records => records.length
    ? records.reduce((sum, ticket) => sum + ticket.confidence, 0) / records.length : null;
  const reasonCounts = new Map();
  for (const ticket of reviews) {
    const reason = ticket.reviewReason || "other";
    reasonCounts.set(reason, (reasonCounts.get(reason) || 0) + 1);
  }
  const queues = [...queueNames, "Unassigned"].map(name => {
    const records = tickets.filter(ticket => (ticket.queue || "Unassigned") === name);
    const closed = records.filter(ticket => ticket.status === "resolved").length;
    return { name, resolved: closed, open: records.length - closed, total: records.length };
  });
  return {
    summary: {
      total: tickets.length,
      open: tickets.length - resolved.length,
      resolved: resolved.length,
      awaiting_review: tickets.filter(ticket => ticket.status === "review").length,
      auto_assigned: automatic.length,
      manual_review: reviews.length,
      overridden: tickets.filter(ticket => ticket.overrides > 0).length,
      mean_auto_confidence: meanConfidence(automatic),
      mean_review_confidence: meanConfidence(reviews),
      mean_resolution_hours: timed.length
        ? timed.reduce((sum, ticket) => sum + (ticket.resolvedAt - ticket.openedAt) / 3_600_000, 0) / timed.length
        : null,
    },
    queues,
    review_reasons: [...reasonCounts].map(([reason, total]) => ({ reason, total })),
  };
}

function showAnalytics({ summary, queues, review_reasons }) {
  const byName = new Map([...queueNames, "Unassigned"].map(name => [name, { name, total: 0, open: 0, resolved: 0 }]));
  for (const queue of queues) byName.set(queue.name, queue);
  const counts = [...byName.values()];
  counts.sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
  const maxTotal = Math.max(1, ...counts.map(queue => queue.total));
  const queueChart = counts.map(queue =>
    '<div class="chart-row"><span>' + escapeHtml(queue.name) + '</span><span class="bar-track" aria-hidden="true"><span class="bar-fill" style="width:' + (100 * queue.total / maxTotal) + '%"></span></span><span class="numeric">' + queue.open + '</span><span class="numeric">' + queue.resolved + '</span></div>'
  ).join("");
  const routeBar = (label, count) => '<div class="route-row"><div class="route-caption"><span>' + label + '</span><strong>' + count + ' of ' + summary.total + '</strong></div><div class="bar-track" aria-hidden="true"><span class="bar-fill" style="width:' + (100 * count / Math.max(1, summary.total)) + '%"></span></div></div>';
  const detail = (label, value) => '<div><span class="legend">' + escapeHtml(label) + '</span><strong>' + escapeHtml(value) + '</strong></div>';
  const confidence = value => value == null ? "—" : (value * 100).toFixed(1) + "%";
  const reasons = review_reasons.map(row => detail(reviewReasonNames[row.reason] || "Other reason", row.total)).join("");

  $("analytics-view").innerHTML =
    '<section class="metrics" aria-label="Helpdesk metrics">'
    + metricMarkup("Open tickets", summary.open, "", "list")
    + metricMarkup("Resolved", summary.resolved, "green", "check")
    + metricMarkup("Tickets with overrides", summary.overridden, "amber", "!")
    + metricMarkup("Mean resolution time", summary.mean_resolution_hours == null ? "—" : duration(summary.mean_resolution_hours), "purple", "clock")
    + '</section><div class="report-grid"><section class="panel report-panel" aria-labelledby="queue-heading"><h2 id="queue-heading">Tickets by queue</h2>'
    + '<div class="queue-chart"><div class="chart-row chart-header"><span>Queue</span><span>Total volume</span><span class="numeric">Open</span><span class="numeric">Resolved</span></div>' + queueChart + '</div></section>'
    + '<section class="panel report-panel" aria-labelledby="routing-heading"><h2 id="routing-heading">Routing outcomes</h2><div class="route-chart">'
    + routeBar("Auto-assigned at intake", summary.auto_assigned) + routeBar("Sent to review at intake", summary.manual_review)
    + '</div><div class="route-detail">'
    + detail("Currently waiting for review", summary.awaiting_review)
    + detail("Mean confidence · auto-assigned", confidence(summary.mean_auto_confidence))
    + detail("Mean confidence · sent to review", confidence(summary.mean_review_confidence))
    + '</div><div class="route-detail"><h3>Why tickets went to review</h3>'
    + (reasons || '<p class="legend">No tickets sent to review.</p>') + '</div></section></div>';
}

async function renderAnalytics() {
  if (service.mode === "preview" && !service.analytics) {
    showAnalytics(previewAnalytics());
    return;
  }
  const request = ++analyticsRequest;
  const account = currentAccount;
  const panel = $("analytics-view");
  panel.innerHTML = '<p class="panel report-panel" role="status">Loading routing analytics…</p>';
  const stillVisible = () => request === analyticsRequest && account === currentAccount && view === "analytics";
  try {
    const report = await service.analytics();
    if (stillVisible()) showAnalytics(report);
  } catch (error) {
    if (!stillVisible() || expired(error)) return;
    panel.replaceChildren();
    showError($("workspace-error"), error);
  }
}

function render() {
  $("login-screen").hidden = Boolean(currentAccount);
  $("workspace").hidden = !currentAccount;
  if (!currentAccount) return;
  renderShell();
  if (view === "analytics") {
    renderAnalytics();
    return;
  }
  const rows = visibleTickets();
  if (!rows.some(ticket => ticket.id === selectedId)) selectedId = rows[0]?.id ?? null;
  renderMetrics();
  renderTicketList(rows);
  renderDetail();
}

async function saveAgentUpdate(event) {
  event.preventDefault();
  const account = currentAccount;
  const form = event.target;
  if (account?.role !== "agent" || form.dataset.busy === "true") return;
  const ticket = allowedTickets().find(record => record.id === selectedId);
  if (!ticket) return;

  const status = $("edit-status").value;
  const queue = status === "review" ? "" : $("edit-queue").value;
  const note = $("update-note").value.trim();
  const errorBox = $("agent-error");
  errorBox.hidden = true;
  if (status === "resolved" && ticket.status !== "resolved" && !note) {
    showError(errorBox, new Error("Add a resolution note for the requester."));
    $("update-note").focus();
    return;
  }
  setBusy(form, true);
  try {
    const result = await service.update(ticket.id, { queue, status, note, revision: ticket.revision });
    if (account !== currentAccount) return;
    replaceTicket(result);
    render();
    notice(reference(result) + (result.status === "resolved" ? " resolved." : " updated."));
  } catch (error) {
    if (account !== currentAccount || expired(error)) return;
    if (error.status === 409) {
      await refreshTickets();
      if (account !== currentAccount) return;
      if (selectedId === ticket.id && $("update-note")) {
        $("update-note").value = note;
        showError($("agent-error"), error);
      } else {
        notice(error.message);
      }
    } else if (errorBox.isConnected) showError(errorBox, error);
    else notice(error.message);
  } finally {
    setBusy(form, false);
  }
}

document.querySelector(".nav").addEventListener("click", event => {
  const button = event.target.closest("[data-view]");
  if (button) navigate(button.dataset.view);
});

$("ticket-metrics").addEventListener("click", event => {
  const button = event.target.closest("[data-metric]");
  if (!button) return;

  const status = button.dataset.metric;
  if (view === "requests") {
    clearFilters();
    $("status-filter").value = status;
    render();
    return;
  }
  if (status === "review") {
    navigate("review");
    return;
  }
  view = "tickets";
  clearFilters();
  $("status-filter").value = status;
  render();
});

$("ticket-rows").addEventListener("click", event => {
  const button = event.target.closest("[data-ticket]");
  if (!button) return;
  selectedId = Number(button.dataset.ticket);
  for (const item of $("ticket-rows").querySelectorAll(".ticket-link")) {
    item.setAttribute("aria-pressed", String(item === button));
    item.closest("tr").classList.toggle("selected", item === button);
  }
  renderDetail();
  if (window.matchMedia("(max-width: 940px)").matches) $("detail-panel").scrollIntoView({ block: "start" });
});

$("detail-content").addEventListener("submit", saveAgentUpdate);
$("detail-content").addEventListener("change", event => {
  if (event.target.id === "edit-status") $("edit-queue").disabled = event.target.value === "review";
});
$("refresh-tickets").addEventListener("click", refreshTickets);
$("search").addEventListener("input", render);
$("queue-filter").addEventListener("change", render);
$("status-filter").addEventListener("change", render);
$("clear-filters").addEventListener("click", () => { clearFilters(); render(); });

const dialog = $("new-dialog");
const newForm = $("new-form");
$("new-ticket").addEventListener("click", () => {
  if (currentAccount?.role !== "employee") return;
  newForm.reset();
  $("new-error").hidden = true;
  requestId = crypto.randomUUID();
  requestText = null;
  dialog.showModal();
});

function closeNewTicket() {
  if (newForm.dataset.busy !== "true") dialog.close();
}
$("close-dialog").addEventListener("click", closeNewTicket);
$("cancel-dialog").addEventListener("click", closeNewTicket);
dialog.addEventListener("cancel", event => {
  if (newForm.dataset.busy === "true") event.preventDefault();
});
newForm.addEventListener("submit", async event => {
  event.preventDefault();
  const account = currentAccount;
  if (account?.role !== "employee" || newForm.dataset.busy === "true") return;
  const subject = $("subject").value.trim();
  const description = $("description").value.trim();
  const errorBox = $("new-error");
  if (!subject || !description) {
    showError(errorBox, new Error("Enter a subject and description."));
    $(!subject ? "subject" : "description").focus();
    return;
  }

  const textKey = JSON.stringify([subject, description]);
  if (requestText && requestText !== textKey) requestId = crypto.randomUUID();
  requestText = textKey;
  errorBox.hidden = true;
  setBusy(newForm, true);
  try {
    const result = await service.create({ subject, description, requestId });
    if (account !== currentAccount) return;
    replaceTicket(result);
    selectedId = result.id;
    dialog.close();
    navigate("requests");
    notice(reference(result) + (result.queue ? " assigned to " + result.queue : " sent to the review queue") + ".");
  } catch (error) {
    if (account === currentAccount && !expired(error)) showError(errorBox, error);
  } finally {
    setBusy(newForm, false);
  }
});

const demoButtons = document.querySelectorAll("[data-account]");
for (const button of demoButtons) {
  button.addEventListener("click", () => {
    $("login-email").value = button.dataset.account + "@ticketdesk.example";
    $("login-password").value = "ticket-demo";
    $("login-error").hidden = true;
    for (const item of demoButtons) item.setAttribute("aria-pressed", String(item === button));
    $("sign-in").focus();
  });
}

const loginForm = $("login-form");
loginForm.addEventListener("input", () => {
  for (const button of demoButtons) button.setAttribute("aria-pressed", "false");
  $("login-error").hidden = true;
});
loginForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (loginForm.dataset.busy === "true") return;
  $("login-error").hidden = true;
  setBusy(loginForm, true);
  try {
    const account = await service.login({ email: $("login-email").value.trim(), password: $("login-password").value });
    await openWorkspace(account);
    loginForm.reset();
    for (const button of demoButtons) button.setAttribute("aria-pressed", "false");
  } catch (error) {
    showError($("login-error"), error);
  } finally {
    setBusy(loginForm, false);
  }
});

const signupButton = $("open-signup");
if (signupButton && service.register) {
  const signupDialog = $("signup-dialog");
  const signupForm = $("signup-form");
  const signupError = $("signup-error");
  signupButton.hidden = false;
  signupButton.addEventListener("click", () => {
    if (loginForm.dataset.busy === "true") return;
    signupForm.reset();
    signupError.hidden = true;
    signupDialog.showModal();
  });
  $("cancel-signup").addEventListener("click", () => {
    if (signupForm.dataset.busy !== "true") signupDialog.close();
  });
  signupDialog.addEventListener("cancel", event => {
    if (signupForm.dataset.busy === "true") event.preventDefault();
  });
  signupForm.addEventListener("input", () => { signupError.hidden = true; });
  signupForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (signupForm.dataset.busy === "true") return;
    signupError.hidden = true;
    setBusy(signupForm, true);
    try {
      const account = await service.register({
        name: $("signup-name").value,
        email: $("signup-email").value,
        password: $("signup-password").value,
      });
      signupForm.reset();
      loginForm.reset();
      signupDialog.close();
      await openWorkspace(account);
    } catch (error) {
      showError(signupDialog.open ? signupError : $("login-error"), error);
    } finally {
      setBusy(signupForm, false);
    }
  });
}

$("sign-out").addEventListener("click", async () => {
  const button = $("sign-out");
  button.disabled = true;
  try {
    await service.logout();
    showLogin();
  } catch (error) {
    if (!expired(error)) showError($("workspace-error"), error);
  } finally {
    button.disabled = false;
  }
});

async function restore() {
  if (service.mode === "preview") {
    $("environment-label").textContent = "Private browser demo";
    $("demo-help").textContent = "Demo tickets and updates stay in this browser. Use sample text.";
  }
  setBusy(loginForm, true);
  try {
    await openWorkspace(await service.session());
  } catch (error) {
    if (error.status !== 401) showError($("login-error"), error);
  } finally {
    setBusy(loginForm, false);
  }
}

render();
restore();
