"""Unit tests for TangleSandbox with a mocked Tangle SDK instance."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from tangle_sandbox.errors import NotFoundError, SandboxError
from tangle_sandbox.errors import TimeoutError as SandboxTimeoutError
from tangle_sandbox.types import ExecResult

from langchain_tangle import TangleSandbox


@dataclass
class FakeFileInfo:
    is_dir: bool = False


@dataclass
class FakeLogEntry:
    type: str
    data: str


@dataclass
class FakeProcess:
    exit_code: int = 0
    entries: list[FakeLogEntry] = field(default_factory=list)
    timeout: bool = False

    def logs(self) -> list[FakeLogEntry]:
        if self.timeout:
            raise SandboxTimeoutError("command timed out")
        return self.entries

    def wait(self) -> int:
        return self.exit_code


@dataclass
class FakeProcessManager:
    spawn_calls: list[tuple[str, int | None]] = field(default_factory=list)
    next_process: FakeProcess = field(
        default_factory=lambda: FakeProcess(
            entries=[FakeLogEntry(type="stdout", data="ok\n")],
        ),
    )

    def spawn(self, command: str, timeout_ms: int | None = None) -> FakeProcess:
        self.spawn_calls.append((command, timeout_ms))
        return self.next_process


@dataclass
class FakeFilesystem:
    files: dict[str, bytes] = field(default_factory=dict)
    directories: set[str] = field(default_factory=set)
    mkdir_calls: list[tuple[str, bool]] = field(default_factory=list)

    def mkdir(self, path: str, *, recursive: bool = False) -> None:
        self.mkdir_calls.append((path, recursive))
        self.directories.add(path)

    def upload_data(self, remote_path: str, data: bytes) -> None:
        if remote_path.endswith("/denied"):
            raise SandboxError("denied", code="FORBIDDEN", status=403)
        self.files[remote_path] = bytes(data)

    def download(self, remote_path: str, local_path: str | None = None) -> bytes:
        del local_path
        if remote_path in self.directories:
            raise NotFoundError("path is a directory")
        if remote_path not in self.files:
            raise NotFoundError(f"{remote_path} not found")
        return self.files[remote_path]

    def stat(self, path: str) -> FakeFileInfo:
        if path in self.directories:
            return FakeFileInfo(is_dir=True)
        if path not in self.files:
            raise NotFoundError(f"{path} not found")
        return FakeFileInfo(is_dir=False)


@dataclass
class FakeSandbox:
    id: str = "sbx_test"
    fs: FakeFilesystem = field(default_factory=FakeFilesystem)
    process: FakeProcessManager = field(default_factory=FakeProcessManager)
    exec_calls: list[tuple[str, int | None]] = field(default_factory=list)
    timeout_next: bool = False
    next_result: ExecResult = field(
        default_factory=lambda: ExecResult(exit_code=0, stdout="ok\n", stderr=""),
    )

    def exec(self, command: str, timeout_ms: int | None = None) -> ExecResult:
        self.exec_calls.append((command, timeout_ms))
        if self.timeout_next:
            raise SandboxTimeoutError("command timed out")
        return self.next_result


@pytest.fixture
def sandbox() -> FakeSandbox:
    return FakeSandbox()


@pytest.fixture
def backend(sandbox: FakeSandbox) -> TangleSandbox:
    return TangleSandbox(sandbox)  # type: ignore[arg-type]


def test_id(backend: TangleSandbox) -> None:
    assert backend.id == "sbx_test"


def test_execute_maps_stdout_and_timeout(
    backend: TangleSandbox, sandbox: FakeSandbox
) -> None:
    result = backend.execute("echo hello", timeout=12)
    assert result.output == "ok\n"
    assert result.exit_code == 0
    assert sandbox.exec_calls == [("echo hello", 12000)]
    assert sandbox.process.spawn_calls == []


def test_execute_appends_stderr(backend: TangleSandbox, sandbox: FakeSandbox) -> None:
    sandbox.next_result = ExecResult(
        exit_code=7, stdout="partial\n", stderr="diagnostic"
    )
    result = backend.execute("false", timeout=30)
    assert result.exit_code == 7
    assert result.output == "partial\n\n<stderr>diagnostic</stderr>"


def test_execute_timeout_returns_124(
    backend: TangleSandbox, sandbox: FakeSandbox
) -> None:
    sandbox.timeout_next = True
    result = backend.execute("sleep 30", timeout=2)
    assert result.exit_code == 124
    assert "timed out after 2 seconds" in result.output


def test_long_command_uses_spawn(backend: TangleSandbox, sandbox: FakeSandbox) -> None:
    result = backend.execute("sleep 700", timeout=700)
    assert result.output == "ok\n"
    assert sandbox.exec_calls == []
    assert sandbox.process.spawn_calls == [("sleep 700", 700000)]


def test_default_timeout_uses_spawn(
    backend: TangleSandbox, sandbox: FakeSandbox
) -> None:
    result = backend.execute("echo hello")
    assert result.output == "ok\n"
    assert sandbox.exec_calls == []
    assert sandbox.process.spawn_calls == [("echo hello", 1800000)]


def test_untimed_command_uses_spawn(
    backend: TangleSandbox, sandbox: FakeSandbox
) -> None:
    result = backend.execute("sleep 1", timeout=0)
    assert result.exit_code == 0
    assert sandbox.process.spawn_calls == [("sleep 1", None)]


def test_spawn_appends_stderr(backend: TangleSandbox, sandbox: FakeSandbox) -> None:
    sandbox.process.next_process = FakeProcess(
        exit_code=7,
        entries=[
            FakeLogEntry(type="stdout", data="partial\n"),
            FakeLogEntry(type="stderr", data="diagnostic"),
        ],
    )
    result = backend.execute("false", timeout=0)
    assert result.exit_code == 7
    assert result.output == "partial\n\n<stderr>diagnostic</stderr>"


def test_execute_rejects_negative_timeout(backend: TangleSandbox) -> None:
    with pytest.raises(ValueError, match="zero or a positive"):
        backend.execute("echo hello", timeout=-1)


def test_upload_and_download_round_trip(
    backend: TangleSandbox, sandbox: FakeSandbox
) -> None:
    uploads = backend.upload_files([("/home/agent/notes.txt", b"hello")])
    assert uploads[0].error is None
    assert sandbox.fs.mkdir_calls == []

    downloads = backend.download_files(["/home/agent/notes.txt"])
    assert downloads[0].error is None
    assert downloads[0].content == b"hello"


def test_paths_outside_home_are_invalid(backend: TangleSandbox) -> None:
    uploads = backend.upload_files([("/tmp/notes.txt", b"hello")])
    downloads = backend.download_files(["/tmp/notes.txt"])
    assert uploads[0].error == "invalid_path"
    assert downloads[0].error == "invalid_path"


def test_relative_paths_are_allowed(backend: TangleSandbox) -> None:
    uploads = backend.upload_files([("notes.txt", b"hello")])
    downloads = backend.download_files(["notes.txt"])
    assert uploads[0].error is None
    assert downloads[0].content == b"hello"


def test_missing_download_is_file_not_found(backend: TangleSandbox) -> None:
    downloads = backend.download_files(["/home/agent/missing.txt"])
    assert downloads[0].error == "file_not_found"
    assert downloads[0].content is None


def test_directory_download_is_is_directory(
    backend: TangleSandbox,
    sandbox: FakeSandbox,
) -> None:
    sandbox.fs.directories.add("/home/agent/notes")
    downloads = backend.download_files(["/home/agent/notes"])
    assert downloads[0].error == "is_directory"


def test_partial_success(backend: TangleSandbox) -> None:
    backend.upload_files([("/home/agent/a.txt", b"a")])
    downloads = backend.download_files(["/home/agent/a.txt", "/home/agent/missing.txt"])
    assert downloads[0].content == b"a"
    assert downloads[1].error == "file_not_found"


def test_upload_permission_denied(backend: TangleSandbox) -> None:
    uploads = backend.upload_files([("/home/agent/denied", b"nope")])
    assert uploads[0].error == "permission_denied"
