# langchain-tangle

Deep Agents sandbox backend for [Tangle](https://tangle.tools).

`TangleSandbox` implements `SandboxBackendProtocol` by wrapping a running
Tangle `SandboxInstance` from the [`tangle-sandbox`](https://pypi.org/project/tangle-sandbox/)
Python SDK.

This package is not published on PyPI yet.

## Docs listing

LangChain lists community sandbox packages after they are published. A hosted
guide is only for packages with at least 50,000 monthly downloads, or packages
that maintainers mark as featured. `langchain-tangle` meets neither condition.

After publish, file an integration listing issue. The default result is an
external listing that links to this README or the Tangle sandbox docs. Do not
add a hosted MDX page for this package unless maintainers feature it.

## Install

```bash
pip install deepagents tangle-sandbox
```

Until `langchain-tangle` is published, install this directory:

```bash
pip install ./packages/langchain-tangle
```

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

Create a key at [id.tangle.tools/app/keys](https://id.tangle.tools/app/keys).
SDK reference: [Python SDK](https://docs.tangle.tools/sandbox/sdk-python).

## What the backend calls

| Deep Agents method | Tangle SDK |
| --- | --- |
| `execute` | `SandboxInstance.exec(command, timeout_ms=...)` |
| `upload_files` | `fs.mkdir(..., recursive=True)` then `fs.upload_data(path, bytes)` |
| `download_files` | `fs.download(path)`, which returns bytes when `local_path` is omitted |
| `id` | `SandboxInstance.id` |

`read`, `write`, and `upload_data` are documented on the
[SandboxInstance](https://docs.tangle.tools/sandbox/sdk-python/instance) and
[files](https://docs.tangle.tools/sandbox/files) pages. Commands run with bash.
The SDK merges stderr into stdout, so `ExecResult.stderr` is empty.

## Gaps

- TODO: `timeout=0` is not mapped. The Tangle Python SDK documents a default
  `timeout_ms` of 30000 and does not document a no-timeout mode.
- TODO: JavaScript `@tangle-network/sandbox` exists, but this package is
  Python only. A JS Deep Agents provider would wrap that SDK separately.
- TODO: Standard `SandboxIntegrationTests` need a live `TANGLE_API_KEY` and
  are not run here.
- TODO: Confirm whether `fs.mkdir` succeeds when the directory already exists.
  The backend calls it before every upload.

## Tests

Mocked unit tests cover `id`, `execute`, timeout mapping, upload, download,
invalid paths, missing files, directory downloads, permission errors, and
partial success. They do not call the Tangle API.

```bash
uv run --directory packages/langchain-tangle --group test pytest
```

Live `SandboxIntegrationTests` need `TANGLE_API_KEY` and are not part of this
draft.
