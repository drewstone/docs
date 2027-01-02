# langchain-tangle

Deep Agents sandbox backend for [Tangle](https://tangle.tools).

`TangleSandbox` implements `SandboxBackendProtocol` by wrapping a running
Tangle `SandboxInstance` from [`tangle-sandbox`](https://pypi.org/project/tangle-sandbox/)
0.2.1.

This package is ready to publish. It is not on PyPI yet.

## Docs listing

LangChain lists community sandbox packages after they are published. A hosted
guide is only for packages with at least 50,000 monthly downloads, or packages
that maintainers mark as featured. `langchain-tangle` meets neither condition.

After publish, file an integration listing issue. The default result is an
external listing that links to this README or the Tangle sandbox docs. Do not
add a hosted MDX page for this package unless maintainers feature it.

## Install

```bash
pip install langchain-tangle
```

Until this package is published, install it from this directory:

```bash
pip install ./packages/langchain-tangle
```

The install pulls `tangle-sandbox>=0.2.1,<0.3.0`.

## Usage

Set `TANGLE_API_KEY`, create a sandbox with the Tangle SDK, then wrap it.

```python
from tangle_sandbox import Sandbox

from langchain_tangle import TangleSandbox

with Sandbox() as client:  # reads TANGLE_API_KEY
    box = client.create(agent=False)
    try:
        backend = TangleSandbox(sandbox=box)
        result = backend.execute("echo hello")
        print(result.output)
    finally:
        box.delete()
```

`agent=False` starts a sandbox without a coding agent. Omit it when the
sandbox should also run Tangle coding agents through `box.prompt()`.

`CreateSandboxOptions` in tangle-sandbox 0.2.1 has no `privilege` field. Do
not pass `privilege` when creating the sandbox for this backend.

Create a key at [id.tangle.tools/app/keys](https://id.tangle.tools/app/keys).
SDK reference: [Python SDK](https://docs.tangle.tools/sandbox/sdk-python).

## What the backend calls

| Deep Agents method | Tangle SDK |
| --- | --- |
| `execute` with a timeout of 1 to 600 seconds | `SandboxInstance.exec(command, timeout_ms=...)` |
| `execute` with a longer timeout, the default 1800 second timeout, or `timeout=0` | `box.process.spawn`, then `logs()` and `wait()` |
| `upload_files` | `fs.mkdir(..., recursive=True)` then `fs.upload_data(path, bytes)` |
| `download_files` | `fs.download(path)`, which returns bytes when `local_path` is omitted |
| `id` | `SandboxInstance.id` |

Python `box.exec()` waits at most 600 seconds. See
[Limits and timeouts](https://docs.tangle.tools/sandbox/limits).

Filesystem calls accept relative workspace paths and absolute paths under
`/home/agent`. Other absolute paths return `invalid_path`.

`read`, `write`, and `upload_data` are documented on the
[SandboxInstance](https://docs.tangle.tools/sandbox/sdk-python/instance) and
[files](https://docs.tangle.tools/sandbox/files) pages. `exec` runs the command
with bash and merges stderr into stdout, so `ExecResult.stderr` is empty.
`process.spawn` runs the command with `/bin/sh`.

## Gaps

- TODO: JavaScript `@tangle-network/sandbox` exists, but this package is
  Python only. A JS Deep Agents provider would wrap that SDK separately.
- TODO: Standard `SandboxIntegrationTests` need a live `TANGLE_API_KEY` and
  are not run here.
- TODO: Confirm whether `fs.mkdir` succeeds when the directory already exists.
  The backend calls it before every upload.

## Tests

Mocked unit tests cover `id`, short `exec` calls, long and untimed `spawn`
calls, timeout mapping, upload, download, `/home/agent` path checks, missing
files, directory downloads, permission errors, and partial success. They do
not call the Tangle API.

```bash
uv run --directory packages/langchain-tangle --group test pytest
```

Live `SandboxIntegrationTests` need `TANGLE_API_KEY` and are not part of this
draft.

## Build

```bash
uv build --directory packages/langchain-tangle
```

Do not publish from this draft.
