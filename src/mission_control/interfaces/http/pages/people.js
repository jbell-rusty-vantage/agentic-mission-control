const statusLine = document.querySelector("[role=status]");
const button = document.querySelector("#confirm");
const path = window.location.pathname;
const isAct = path.startsWith("/acts/");
const enrolling = path.startsWith("/enrol/");
async function post(step, body) {
  return send(path + "/" + step, body);
}
async function send(url, body) {
  const token = document.cookie.split("; ").find((entry) => entry.startsWith("mc_page="));
  const response = await fetch(url, {
    method: "POST", credentials: "same-origin", headers: {
      "Content-Type": "application/json", "X-MC-Page": token ? token.slice(8) : ""
    }, body: JSON.stringify(body)
  });
  if (!response.ok) throw new Error(await refusalText(response));
  return response.json();
}
async function readRun(operation, fields) {
  const result = await send("/v1/reads/" + operation, fields);
  if (!result.reply) throw new Error("This record is unavailable.");
  return result.reply;
}
// Only show the authorized frozen revisions. Never treat report text as markup or instructions.
async function displayRound(fields) {
  const [run_id, ...parts] = fields.task.split("/");
  const address = parts.join("/");
  const {packet, packet_hash} = await readRun("run_round", {run_id, address, round: fields.round});
  if (packet_hash !== fields.packet_hash || packet.run !== run_id ||
      packet.address !== address || packet.round !== fields.round) {
    throw new Error("The review packet does not match this action.");
  }
  const details = document.querySelector("#details");
  details.textContent += "\n\nReview packet\n" + JSON.stringify(packet, null, 2);
  let remaining = 65536;
  for (const entry of packet.entries) {
    if (entry.media_type !== "text/plain" || entry.size > remaining || entry.size <= 0) {
      details.textContent += "\nNo inline preview for " + entry.binding;
      continue;
    }
    const {address, attempt, output, revision} = entry;
    const body = await readRun("run_output_body", {
      run_id, address, attempt, output, revision, offset: 0, limit: entry.size
    });
    if (body.state !== "available" || body.hash !== entry.hash || body.revision_ref !== entry.revision_id || body.next_offset != null ||
        body.returned_bytes !== entry.size) throw new Error("The frozen output is unavailable.");
    const bytes = Uint8Array.from(atob(body.data_base64), c => c.charCodeAt(0));
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    const hash = "sha256:" + Array.from(digest, b => b.toString(16).padStart(2, "0")).join("");
    if (hash !== entry.hash || bytes.length !== entry.size) throw new Error("Output digest mismatch.");
    remaining -= entry.size;
    details.textContent += "\n\n" + entry.binding + " Ã‚Â· revision " + revision + "\n" +
      new TextDecoder("utf-8", {fatal: true}).decode(bytes);
  }
}
// A refused act says what, why and the fix (U23); the ceremony's own denials stay vague on purpose.
async function refusalText(response) {
  const body = await response.json().catch(() => null);
  const refusal = body && Array.isArray(body.refusals) ? body.refusals[0] : null;
  if (!refusal) return "The request is unavailable or the session has expired.";
  const fix = refusal.remedy && refusal.remedy.text ? " Fix: " + refusal.remedy.text : "";
  return refusal.what + " " + refusal.why + fix;
}
async function load() {
  if (isAct) {
    const act = await post("show", {});
    document.querySelector("#details").textContent = JSON.stringify({operation: act.operation, fields: act.fields}, null, 2);
    if (act.operation === "access_record_grant") {
      const details = document.querySelector("#details");
      button.textContent = act.fields.enabled ? "Grant record access" : "Revoke record access";
      const scope = act.fields.prefix || "the entire run, including its transcript and captured files";
      details.textContent = (act.fields.enabled ? "Allow access to " : "Remove access to ") +
        scope + ". Review the run and reader IDs. This does not approve a launch or a review.\n\n" +
        details.textContent;
    }
    if (act.operation === "access_launch_delegation") {
      const revoking = act.fields.action === "revoke";
      button.textContent = revoking ? "Sign revocation" : "Sign 24-hour delegation";
      const warning = revoking
        ? "Block future starts under this delegation. Running missions continue."
        : "Unlimited paid starts for 24 hours from signing. No dollar or run limit. " +
          "Only new missions sealed by this agent for you, without publication targets. " +
          "Review gates remain. Expiry or revocation leaves running missions active.";
      const details = document.querySelector("#details");
      details.textContent = warning + "\n\n" + details.textContent;
    }
    if (act.state === "settled") {
      statusLine.textContent = "Already confirmed.";
      return;
    }
    if (act.operation === "control_review_resolve") await displayRound(act.fields);
  }
  button.disabled = false;
}
button.addEventListener("click", async () => {
  button.disabled = true;
  try {
    const {state, options} = await post("options", {});
    const publicKey = enrolling ? PublicKeyCredential.parseCreationOptionsFromJSON(options)
                                : PublicKeyCredential.parseRequestOptionsFromJSON(options);
    const credential = enrolling ? await navigator.credentials.create({publicKey})
                                 : await navigator.credentials.get({publicKey});
    const reply = await post(isAct ? "confirm" : "verify", {state, credential: credential.toJSON()});
    statusLine.textContent = isAct ? JSON.stringify(reply) : "Signed in.";
  } catch (error) {
    statusLine.textContent = error.message;
    button.disabled = false;
  }
});
load().catch((error) => { statusLine.textContent = error.message; });
