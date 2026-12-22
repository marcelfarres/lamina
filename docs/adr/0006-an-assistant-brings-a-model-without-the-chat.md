# 6. An assistant brings a model without the chat

Date: 2026-12-14

## Context

An assistant can open another model in the person's tab (ADR 0004). A model file is often many megabytes. If it goes
through the chat, it fills the assistant's memory and costs the person money. The assistant can run on the same
computer as Lamina, on another computer, or in a web page with no computer at all.

Each way to bring a file is also a way to misuse the server: to read files of its computer, or to make it fetch
addresses of the private network.

## Decision

The file never goes through the chat. `open_model` has four ways (owner, 2026-12-13):

- **`upload`**, from any computer with a shell. The answer is a `curl` command with a link that works once, for ten
  minutes, for this tab only. The server does not keep the link, only a seal made from it and the pairing's token. So
  the link ends when the pairing ends.
- **`file`**, a path, only when the assistant runs on Lamina's computer. The call must come from that computer, and
  its address and host name must say so. Only model files are read. Only a local start (a starter or `lamina3d`) turns
  this on, with `LAMINA_OWN_FILES=1`.
- **`link`**, an https link, which the server downloads. Only public addresses are allowed. The server connects to the
  address that it checked, so a name that changes between the check and the connection gives nothing. Each redirect is
  checked again. A download takes at most 60 seconds and 200 MB, or `LAMINA_MAX_UPLOAD_MB`.
- **`example`**, one of the bundled examples.

The technique and the settings stay. What belonged to the last model goes: its size, its turn, the edits of its parts,
its project name and its version. The page shows a button that goes back to the person's own model.

## Consequences

- A reverse proxy on Lamina's computer must send on the original `Host` and the `X-Forwarded-For` header. Without them
  each call seems to come from that computer. A server started from the source or in Docker reads no paths in that case
  either. For `lamina3d` behind a proxy, set `LAMINA_OWN_FILES=0`.
- `file` does not work with Lamina in Docker: the container does not see the computer's files. `upload` does.
- A one-use link, and a request that only one open tab may take, are claimed under a file that only one process can
  make. A delete does not decide it: on Windows, two deletes of one file at the same time can both report success.
