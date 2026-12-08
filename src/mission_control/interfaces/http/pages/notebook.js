const screenInput = document.querySelector("#screen");
const filename = document.querySelector("#filename");
const contents = document.querySelector("#contents");
const statusLine = document.querySelector("[role=status]");
async function notebook(save) {
  const page = document.cookie.split("; ").find((item) => item.startsWith("mc_page="));
  const response = await fetch(location.pathname + "/edit" + location.search, {
    method:"POST", credentials:"same-origin", headers:{"Content-Type":"application/json","X-MC-Page":page ? page.slice(8) : ""},
    body:JSON.stringify(save ? {screen:screenInput.value,filename:filename.value,contents:contents.value} : {})
  });
  if (!response.ok) throw new Error("This workspace capability has closed.");
  const result = await response.json();
  screenInput.value=result.screen;
  filename.value=result.filename || "";
  contents.value=result.contents;
  statusLine.textContent=save ? "Saved " + result.hash : "Workspace open";
}
document.querySelector("button").onclick=()=>notebook(true).catch(e=>statusLine.textContent=e.message);
notebook(false).catch(e=>statusLine.textContent=e.message);
