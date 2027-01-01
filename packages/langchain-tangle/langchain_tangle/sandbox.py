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

_TIMEOUT_EXIT_CODE = 124
"""Exit code returned when a command exceeds its timeout."""

_HTTP_FORBIDDEN = 403
_HTTP_NOT_FOUND = 404


def _is_absolute_sandbox_path(path: str) -> bool:
    """Return whether `path` is an absolute POSIX path inside the sandbox."""
    return path.startswith("/") and "\x00" not in path


def _parent_directory(path: str) -> str | None:
    """Return the parent directory of an absolute path, or `None` for `/`."""
    parent = str(PurePosixPath(path).parent)
    if parent in {"", ".", "/"}:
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
        if timeout <= 0:
            msg = "timeout must be a positive number of seconds"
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
                complete. If `None`, uses the backend default. `0` is not
                supported: the Tangle SDK requires a positive `timeout_ms`.
        """
        effective_timeout = self._default_timeout if timeout is None else timeout
        if effective_timeout <= 0:
            msg = "timeout must be a positive number of seconds"
            raise ValueError(msg)

        try:
            result = self._sandbox.exec(
                command,
                timeout_ms=effective_timeout * 1000,
            )
        except SandboxTimeoutError:
            return ExecuteResponse(
                output=f"Command timed out after {effective_timeout} seconds",
                exit_code=_TIMEOUT_EXIT_CODE,
                truncated=False,
            )

        output = result.stdout or ""
        if result.stderr:
            output += f"\n<stderr>{result.stderr}</stderr>"
        return ExecuteResponse(
            output=output,
            exit_code=result.exit_code,
            truncated=False,
        )

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        """Upload files into the sandbox."""
        responses: list[FileUploadResponse] = []
        for path, content in files:
            if not _is_absolute_sandbox_path(path):
                responses.append(FileUploadResponse(path=path, error=INVALID_PATH))
                continue
            try:
                parent = _parent_directory(path)
                if parent is not None:
                    self._sandbox.fs.mkdir(parent, recursive=True)
                self._sandbox.fs.upload_data(path, content)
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
            if not _is_absolute_sandbox_path(path):
                responses.append(
                    FileDownloadResponse(
                        path=path,
                        content=None,
                        error=INVALID_PATH,
                    ),
                )
                continue
            try:
                content = self._sandbox.fs.download(path)
            except (SandboxError, OSError, ValueError) as error:
                responses.append(
                    FileDownloadResponse(
                        path=path,
                        content=None,
                        error=self._download_error(path, error),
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
