"""Tangle sandbox backend for Deep Agents."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from deepagents.backends.protocol import (
    FILE_NOT_FOUND,
    INVALID_PATH,
    IS_DIRECTORY,
    PERMISSION_DENIED,
    ExecuteResponse,
    FileDownloadResponse,
    FileUploadResponse,
)
from deepagents.backends.sandbox import BaseSandbox
from tangle_sandbox.errors import (
    NotFoundError,
    SandboxError,
    ValidationError,
)
from tangle_sandbox.errors import TimeoutError as SandboxTimeoutError

if TYPE_CHECKING:
    from tangle_sandbox.instance import SandboxInstance

_DEFAULT_TIMEOUT_SECONDS = 30 * 60
"""Default command timeout used when `execute()` is called without `timeout`."""

_EXEC_MAX_TIMEOUT_SECONDS = 600
"""Python `box.exec()` waits at most 600 seconds on tangle-sandbox 0.2.1."""

_TIMEOUT_EXIT_CODE = 124
"""Exit code returned when a command exceeds its timeout."""

_HOME = "/home/agent"
"""Filesystem calls on tangle-sandbox 0.2.1 are limited to this directory."""

_HTTP_FORBIDDEN = 403
_HTTP_NOT_FOUND = 404


def _workspace_path(path: str) -> str | None:
    """Return a path under `/home/agent`, or `None` when the path is not allowed."""
    if not path or "\x00" in path:
        return None
    pure = PurePosixPath(path)
    if ".." in pure.parts:
        return None
    if path.startswith("/"):
        if path == _HOME or path.startswith(f"{_HOME}/"):
            return path
        return None
    return path


def _parent_directory(path: str) -> str | None:
    """Return the parent directory of a workspace path, if one should be created."""
    parent = str(PurePosixPath(path).parent)
    if parent in {"", ".", "/", _HOME}:
        return None
    return parent


def _map_file_error(error: BaseException) -> str:
    """Map a Tangle SDK error onto a Deep Agents file-operation error code."""
    if isinstance(error, ValidationError):
        return INVALID_PATH
    if isinstance(error, NotFoundError):
        return FILE_NOT_FOUND
    if isinstance(error, SandboxError):
        if error.status == _HTTP_FORBIDDEN or error.code in {
            "FORBIDDEN",
            "PERMISSION_DENIED",
        }:
            return PERMISSION_DENIED
        if error.status == _HTTP_NOT_FOUND or error.code in {
            "NOT_FOUND",
            "SIDECAR_NOT_FOUND",
        }:
            return FILE_NOT_FOUND
        if error.code:
            return error.code
    return str(error)


def _is_timeout(error: BaseException) -> bool:
    """Return whether the SDK reported a command timeout."""
    if isinstance(error, SandboxTimeoutError):
        return True
    return isinstance(error, SandboxError) and error.code == "PROCESS_TIMEOUT"


class TangleSandbox(BaseSandbox):
    """Tangle sandbox implementation conforming to `SandboxBackendProtocol`.

    Create a sandbox with the Tangle Python SDK, then wrap the returned
    `SandboxInstance`. Filesystem tools other than upload and download come
    from `BaseSandbox` and run through `execute()`.
    """

    def __init__(
        self,
        sandbox: SandboxInstance,
        *,
        timeout: int = _DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        """Wrap an existing Tangle sandbox.

        Args:
            sandbox: Running `SandboxInstance` from `tangle_sandbox.Sandbox`.
            timeout: Default command timeout in seconds when `execute()` is
                called without an explicit `timeout`.
        """
        if timeout < 0:
            msg = "timeout must be zero or a positive number of seconds"
            raise ValueError(msg)
        self._sandbox = sandbox
        self._default_timeout = timeout

    @property
    def id(self) -> str:
        """Return the Tangle sandbox id."""
        return self._sandbox.id

    def execute(
        self,
        command: str,
        *,
        timeout: int | None = None,
    ) -> ExecuteResponse:
        """Execute a shell command inside the sandbox.

        Args:
            command: Shell command string to execute.
            timeout: Maximum time in seconds to wait for the command to
                complete. If `None`, uses the backend default. `0` means no
                timeout. Commands longer than 600 seconds, and untimed
                commands, run through `box.process.spawn`.
        """
        effective_timeout = self._default_timeout if timeout is None else timeout
        if effective_timeout < 0:
            msg = "timeout must be zero or a positive number of seconds"
            raise ValueError(msg)

        if effective_timeout == 0 or effective_timeout > _EXEC_MAX_TIMEOUT_SECONDS:
            return self._execute_with_spawn(command, timeout=effective_timeout)
        return self._execute_with_exec(command, timeout=effective_timeout)

    def _execute_with_exec(self, command: str, *, timeout: int) -> ExecuteResponse:
        """Run a command with `box.exec()`, which waits at most 600 seconds."""
        try:
            result = self._sandbox.exec(command, timeout_ms=timeout * 1000)
        except (SandboxTimeoutError, SandboxError) as error:
            if _is_timeout(error):
                return ExecuteResponse(
                    output=f"Command timed out after {timeout} seconds",
                    exit_code=_TIMEOUT_EXIT_CODE,
                    truncated=False,
                )
            raise

        output = result.stdout or ""
        if result.stderr:
            output += f"\n<stderr>{result.stderr}</stderr>"
        return ExecuteResponse(
            output=output,
            exit_code=result.exit_code,
            truncated=False,
        )

    def _execute_with_spawn(self, command: str, *, timeout: int) -> ExecuteResponse:
        """Run a long or untimed command with `box.process.spawn`."""
        timeout_ms = None if timeout == 0 else timeout * 1000
        try:
            process = self._sandbox.process.spawn(command, timeout_ms=timeout_ms)
            stdout: list[str] = []
            stderr: list[str] = []
            truncated = False
            for entry in process.logs():
                if entry.type == "stdout":
                    stdout.append(entry.data)
                elif entry.type == "stderr":
                    stderr.append(entry.data)
                elif entry.type == "gap":
                    truncated = True
            exit_code = process.wait()
        except (SandboxTimeoutError, SandboxError) as error:
            if _is_timeout(error):
                label = "no timeout" if timeout == 0 else f"{timeout} seconds"
                return ExecuteResponse(
                    output=f"Command timed out after {label}",
                    exit_code=_TIMEOUT_EXIT_CODE,
                    truncated=False,
                )
            raise

        output = "".join(stdout)
        stderr_text = "".join(stderr)
        if stderr_text:
            output += f"\n<stderr>{stderr_text}</stderr>"
        return ExecuteResponse(
            output=output,
            exit_code=exit_code,
            truncated=truncated,
        )

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        """Upload files into the sandbox."""
        responses: list[FileUploadResponse] = []
        for path, content in files:
            workspace_path = _workspace_path(path)
            if workspace_path is None:
                responses.append(FileUploadResponse(path=path, error=INVALID_PATH))
                continue
            try:
                parent = _parent_directory(workspace_path)
                if parent is not None:
                    self._sandbox.fs.mkdir(parent, recursive=True)
                self._sandbox.fs.upload_data(workspace_path, content)
            except (SandboxError, OSError, ValueError) as error:
                responses.append(
                    FileUploadResponse(path=path, error=_map_file_error(error)),
                )
            else:
                responses.append(FileUploadResponse(path=path, error=None))
        return responses

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        """Download files from the sandbox."""
        responses: list[FileDownloadResponse] = []
        for path in paths:
            workspace_path = _workspace_path(path)
            if workspace_path is None:
                responses.append(
                    FileDownloadResponse(
                        path=path,
                        content=None,
                        error=INVALID_PATH,
                    ),
                )
                continue
            try:
                content = self._sandbox.fs.download(workspace_path)
            except (SandboxError, OSError, ValueError) as error:
                responses.append(
                    FileDownloadResponse(
                        path=path,
                        content=None,
                        error=self._download_error(workspace_path, error),
                    ),
                )
                continue
            if not isinstance(content, (bytes, bytearray)):
                responses.append(
                    FileDownloadResponse(
                        path=path,
                        content=None,
                        error="unexpected_download_result",
                    ),
                )
                continue
            responses.append(
                FileDownloadResponse(path=path, content=bytes(content), error=None),
            )
        return responses

    def _download_error(self, path: str, error: BaseException) -> str:
        """Return a download error, using `stat` to detect directories."""
        mapped = _map_file_error(error)
        try:
            info = self._sandbox.fs.stat(path)
        except SandboxError:
            return mapped
        if getattr(info, "is_dir", False):
            return IS_DIRECTORY
        return mapped
