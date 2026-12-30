// Sends a G-code file to the machine in pieces, each confirmed before the next,
// so there is no limit on the file's size.
const PIECE = 256 * 1024;

async function uploadFile(file, {base = "./", progress = () => {}, confirmOverwrite = () => false} = {}) {
  const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  const send = async (op, seq, body, extra = {}) => {
    const query = new URLSearchParams({op, id, seq, ...extra});
    try {
      const response = await fetch(`${base}upload?${query}`,
        {method: "POST", headers: {"X-Requested-With": "cnc-monitor"}, body});
      return await response.json();
    } catch (e) {
      return {ok: false, message: "Cannot reach the add-on"};
    }
  };

  const start = overwrite => send("start", 0, null, {name: file.name, size: file.size, overwrite: overwrite ? 1 : 0});
  let reply = await start(false);
  if (!reply.ok && reply.exists) {
    if (!confirmOverwrite(file.name)) return {ok: false, message: "Not uploaded: the file already exists."};
    reply = await start(true);
  }
  let seq = 0;
  for (let at = 0; reply.ok && at < file.size; at += PIECE) {
    reply = await send("piece", ++seq, file.slice(at, at + PIECE));
    progress(Math.min(at + PIECE, file.size) / file.size);
  }
  if (reply.ok) reply = await send("end", ++seq, null);
  return reply;
}
