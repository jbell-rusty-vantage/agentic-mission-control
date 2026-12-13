const statusLine = document.querySelector("[role=status]");
const button = document.querySelector("#confirm");
const path = window.location.pathname;
const isAct = path.startsWith("/acts/");
const enrolling = path.startsWith("/enrol/");
async function post(step, body) {
  const token = document.cookie.split("; ").find((entry) => entry.startsWith("mc_page="));
  const response = await fetch(path + "/" + step, {
    method: "POST", credentials: "same-origin", headers: {
      "Content-Type": "application/json", "X-MC-Page": token ? token.slice(8) : ""
    }, body: JSON.stringify(body)
  });
  if (!response.ok) throw new Error(await refusalText(response));
  return response.json();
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
    if (act.state === "settled") {
      statusLine.textContent = "Already confirmed.";
      return;
    }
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
