"""Atomic in-memory request ownership and capacity primitives."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, AsyncIterator

from openmedia.choices import ChoiceKind, ChoiceSet, choose
from openmedia.diagnostics import event
from openmedia.models import (
    DeliveryResult,
    DownloadRequest,
    FormatOption,
    MediaKind,
    MediaMetadata,
    RequestState,
)
from openmedia.sources import RESOLUTION_FAILURES, DownloadResult, InspectResult
from openmedia.sources.shortlinks import RULES as SHORT_LINK_RULES


# A tap can arrive while its card is still being recorded; it waits this long, then is stale.
# Fixed in code like the other deadlines.
PUBLICATION_WAIT_SECONDS = 5


class AdmissionOutcome(StrEnum):
    ADMITTED = "admitted"
    REPLACED = "replaced"
    USER_BUSY = "user_busy"
    WORK_BUSY = "work_busy"
    INSTAGRAM_BUSY = "instagram_busy"
    PENDING_FULL = "pending_full"
    DUPLICATE_ID = "duplicate_id"


class SelectionOutcome(StrEnum):
    ACCEPTED = "accepted"
    PROCESSING = "processing"
    WORK_BUSY = "work_busy"
    INSTAGRAM_BUSY = "instagram_busy"
    NOT_FOUND = "not_found"
    NOT_OWNER = "not_owner"
    STALE = "stale"
    EXPIRED = "expired"
    COMPLETED = "completed"
    REPLACED = "replaced"
    INVALID_OPTION = "invalid_option"


@dataclass(frozen=True, slots=True)
class AdmissionResult:
    outcome: AdmissionOutcome
    request: DownloadRequest | None = None
    replaced_request_id: str | None = None


@dataclass(frozen=True, slots=True)
class SelectionResult:
    outcome: SelectionOutcome
    request: DownloadRequest | None = None
    option: FormatOption | None = None


@dataclass(frozen=True, slots=True)
class TerminalRecord:
    request_id: str
    user_id: int
    chat_id: int
    state: RequestState
    terminal_at: float
    confirmed_message_id: int | None = None


@dataclass(slots=True)
class _LockEntry:
    lock: asyncio.Lock
    references: int = 0


Notifier = Callable[[], Awaitable[Any]]


class RequestRegistry:
    """Own all mutable request state and reserve finite capacity without waiting."""

    def __init__(
        self,
        *,
        max_workers: int = 2,
        max_instagram_workers: int = 1,
        max_pending: int = 100,
        selection_seconds: int = 900,
        processing_seconds: int = 600,
        terminal_ttl: int = 900,
        terminal_limit: int = 1_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        for name, value in (
            ("max_workers", max_workers),
            ("max_instagram_workers", max_instagram_workers),
            ("max_pending", max_pending),
            ("terminal_ttl", terminal_ttl),
            ("terminal_limit", terminal_limit),
        ):
            if value <= 0:
                raise ValueError(f"{name} must be positive")
        if max_instagram_workers > max_workers:
            raise ValueError("Instagram worker capacity cannot exceed global capacity")
        self.max_workers = max_workers
        self.max_instagram_workers = max_instagram_workers
        self.max_pending = max_pending
        self.selection_seconds = selection_seconds
        self.processing_seconds = processing_seconds
        self.terminal_ttl = terminal_ttl
        self.terminal_limit = terminal_limit
        self.monotonic = monotonic
        self.publication_wait_seconds = PUBLICATION_WAIT_SECONDS

        self.requests_by_id: dict[str, DownloadRequest] = {}
        self.active_request_by_user: dict[int, str] = {}
        self.terminal_by_id: OrderedDict[str, TerminalRecord] = OrderedDict()
        self._user_locks: dict[int, _LockEntry] = {}
        self._registry_lock = asyncio.Lock()
        self._work_reservations: set[str] = set()
        self._instagram_reservations: set[str] = set()
        self._pending_reservations: set[str] = set()
        # Set when a request leaves CHECKING; a tap that beats publication waits on it.
        self._left_checking: dict[str, asyncio.Event] = {}
        self._closed = False
        self.source_busy: Callable[[str], bool] = lambda platform: False

    @property
    def active_work_count(self) -> int:
        return len(self._work_reservations)

    @property
    def instagram_work_count(self) -> int:
        return len(self._instagram_reservations)

    @property
    def pending_count(self) -> int:
        return len(self._pending_reservations)

    @property
    def user_lock_count(self) -> int:
        return len(self._user_locks)

    def new_request(
        self,
        *,
        user_id: int,
        chat_id: int,
        source_url: str,
        platform: str,
        media_id: str,
    ) -> DownloadRequest:
        return DownloadRequest(
            request_id=secrets.token_hex(16),
            user_id=user_id,
            chat_id=chat_id,
            source_url=source_url,
            platform=platform,
            media_id=media_id,
            state=RequestState.CHECKING,
            created_at=self.monotonic(),
        )

    async def admit(self, request: DownloadRequest) -> AdmissionResult:
        if request.state is not RequestState.CHECKING:
            raise ValueError("new requests must start in checking state")
        async with self._user_guard(request.user_id):
            async with self._registry_lock:
                self._prune_terminal_locked(self.monotonic())
                if self._closed:
                    return AdmissionResult(AdmissionOutcome.WORK_BUSY)
                if request.request_id in self.requests_by_id or request.request_id in self.terminal_by_id:
                    return AdmissionResult(AdmissionOutcome.DUPLICATE_ID)
                active_id = self.active_request_by_user.get(request.user_id)
                active = self.requests_by_id.get(active_id) if active_id else None
                if active is not None and active.state is not RequestState.AWAITING_SELECTION:
                    return AdmissionResult(AdmissionOutcome.USER_BUSY, active)
                capacity = self._capacity_outcome(request.platform, needs_pending=active is None)
                if capacity is not None:
                    # Most importantly, do not invalidate an existing awaiting preview.
                    return AdmissionResult(capacity, active)

                replaced_id: str | None = None
                if active is not None:
                    replaced_id = active.request_id
                    self._pending_reservations.discard(active.request_id)
                    self._terminalize_locked(active, RequestState.REPLACED, self.monotonic())

                self.requests_by_id[request.request_id] = request
                self.active_request_by_user[request.user_id] = request.request_id
                self._work_reservations.add(request.request_id)
                self._pending_reservations.add(request.request_id)
                if self._is_instagram(request):
                    self._instagram_reservations.add(request.request_id)
                outcome = AdmissionOutcome.REPLACED if replaced_id else AdmissionOutcome.ADMITTED
                return AdmissionResult(outcome, request, replaced_id)

    async def publish_preview(
        self,
        request_id: str,
        *,
        metadata: MediaMetadata,
        options: Sequence[FormatOption],
        preview_message_id: int,
        now: float | None = None,
    ) -> bool:
        """Publish only while the same request is still the active checking request."""
        async with self._registry_lock:
            request = self.requests_by_id.get(request_id)
            if (
                request is None
                or request.state is not RequestState.CHECKING
                or self.active_request_by_user.get(request.user_id) != request_id
                or request_id not in self._work_reservations
            ):
                return False
            bound_options = tuple(options)
            if not bound_options:
                raise ValueError("a preview requires at least one option")
            request.metadata = metadata
            request.options = bound_options
            request.preview_message_id = preview_message_id
            request.preview_expires_at = (self.monotonic() if now is None else now) + self.selection_seconds
            request.state = RequestState.AWAITING_SELECTION
            self._work_reservations.discard(request_id)
            self._instagram_reservations.discard(request_id)
            self._signal_left_checking_locked(request_id)
            return True

    async def publish_and_claim(
        self,
        request_id: str,
        *,
        metadata: MediaMetadata,
        options: Sequence[FormatOption],
        preview_message_id: int,
        now: float | None = None,
    ) -> SelectionResult:
        """Publish a single-choice request and claim it at once, with no tap (research R8).

        Same eligibility as ``publish_preview``; the work (and Instagram) reservation taken at
        admission is kept rather than released, because the download starts immediately. Only
        the registry lock is needed: ``submit`` is the sole writer while a request is checking.
        """
        bound_options = tuple(options)
        if len(bound_options) != 1:
            raise ValueError("an automatic claim requires exactly one option")
        option = bound_options[0]
        if option.option_id != 0:
            raise ValueError("the automatic option must be bound to option_id 0")
        async with self._registry_lock:
            request = self.requests_by_id.get(request_id)
            if request is None:
                terminal = self.terminal_by_id.get(request_id)
                if terminal is not None and terminal.state is RequestState.REPLACED:
                    return SelectionResult(SelectionOutcome.REPLACED)
                return SelectionResult(SelectionOutcome.NOT_FOUND)
            if (
                request.state is not RequestState.CHECKING
                or self.active_request_by_user.get(request.user_id) != request_id
                or request_id not in self._work_reservations
            ):
                return SelectionResult(SelectionOutcome.STALE, request)
            current = self.monotonic() if now is None else now
            request.metadata = metadata
            request.options = bound_options
            request.preview_message_id = preview_message_id
            request.preview_expires_at = None
            request.selected_option_id = option.option_id
            request.processing_deadline = current + self.processing_seconds
            request.state = RequestState.DOWNLOADING
            self._pending_reservations.discard(request_id)
            self._signal_left_checking_locked(request_id)
            return SelectionResult(SelectionOutcome.ACCEPTED, request, option)

    async def _await_publication(self, request_id: str) -> None:
        """Let a tap that beat its own card's publication wait, bounded, for the record.

        The card and its buttons reach Telegram before ``publish_preview`` records the request
        as awaiting selection. Request IDs are fresh, so a tap on a request still CHECKING can
        only come from that card. Waiting happens before the user lock is taken, so a new link
        from the same user is never held up; the normal checks then run on the settled state.
        """
        async with self._registry_lock:
            request = self.requests_by_id.get(request_id)
            if request is None or request.state is not RequestState.CHECKING:
                return
            event = self._left_checking.setdefault(request_id, asyncio.Event())
        try:
            async with asyncio.timeout(self.publication_wait_seconds):
                await event.wait()
        except TimeoutError:
            pass

    async def claim_selection(
        self,
        request_id: str,
        *,
        user_id: int,
        chat_id: int,
        preview_message_id: int,
        option_id: int,
        now: float | None = None,
    ) -> SelectionResult:
        await self._await_publication(request_id)
        async with self._user_guard(user_id):
            async with self._registry_lock:
                request = self.requests_by_id.get(request_id)
                if request is None:
                    terminal = self.terminal_by_id.get(request_id)
                    if terminal is not None:
                        if terminal.user_id != user_id or terminal.chat_id != chat_id:
                            return SelectionResult(SelectionOutcome.NOT_OWNER)
                        if terminal.state is RequestState.COMPLETED:
                            return SelectionResult(SelectionOutcome.COMPLETED)
                        if terminal.state is RequestState.EXPIRED:
                            return SelectionResult(SelectionOutcome.EXPIRED)
                        if terminal.state is RequestState.REPLACED:
                            return SelectionResult(SelectionOutcome.REPLACED)
                    return SelectionResult(SelectionOutcome.NOT_FOUND)
                if request.user_id != user_id or request.chat_id != chat_id:
                    return SelectionResult(SelectionOutcome.NOT_OWNER)
                if self.active_request_by_user.get(user_id) != request_id:
                    return SelectionResult(SelectionOutcome.STALE, request)
                if request.state is not RequestState.AWAITING_SELECTION:
                    return SelectionResult(SelectionOutcome.PROCESSING if request.state in {RequestState.DOWNLOADING, RequestState.SENDING} else SelectionOutcome.STALE, request)
                current = self.monotonic() if now is None else now
                if request.preview_expires_at is None or current >= request.preview_expires_at:
                    self._terminalize_locked(request, RequestState.EXPIRED, current)
                    return SelectionResult(SelectionOutcome.EXPIRED)
                if request.preview_message_id != preview_message_id:
                    return SelectionResult(SelectionOutcome.STALE, request)
                try:
                    option = request.option(option_id)
                except KeyError:
                    return SelectionResult(SelectionOutcome.INVALID_OPTION, request)
                if option.availability != "selectable":
                    return SelectionResult(SelectionOutcome.INVALID_OPTION, request)

                if self._closed:
                    return SelectionResult(SelectionOutcome.WORK_BUSY, request)
                capacity = self._capacity_outcome(request.platform, needs_pending=False)
                if capacity is AdmissionOutcome.INSTAGRAM_BUSY:
                    return SelectionResult(SelectionOutcome.INSTAGRAM_BUSY, request)
                if capacity is not None:
                    return SelectionResult(SelectionOutcome.WORK_BUSY, request)

                self._work_reservations.add(request_id)
                if self._is_instagram(request):
                    self._instagram_reservations.add(request_id)
                self._pending_reservations.discard(request_id)
                request.selected_option_id = option_id
                request.processing_deadline = current + self.processing_seconds
                request.state = RequestState.DOWNLOADING
                return SelectionResult(SelectionOutcome.ACCEPTED, request, option)

    async def authorize_preview_callback(
        self,
        request_id: str,
        *,
        user_id: int,
        chat_id: int,
        preview_message_id: int,
        now: float | None = None,
    ) -> SelectionResult:
        """Authorize pagination without changing or exposing another user's request."""
        async with self._user_guard(user_id):
            async with self._registry_lock:
                request = self.requests_by_id.get(request_id)
                if request is None:
                    terminal = self.terminal_by_id.get(request_id)
                    if terminal is not None and (
                        terminal.user_id != user_id or terminal.chat_id != chat_id
                    ):
                        return SelectionResult(SelectionOutcome.NOT_OWNER)
                    if terminal is not None and terminal.state is RequestState.COMPLETED:
                        return SelectionResult(SelectionOutcome.COMPLETED)
                    if terminal is not None and terminal.state is RequestState.EXPIRED:
                        return SelectionResult(SelectionOutcome.EXPIRED)
                    if terminal is not None and terminal.state is RequestState.REPLACED:
                        return SelectionResult(SelectionOutcome.REPLACED)
                    return SelectionResult(SelectionOutcome.NOT_FOUND)
                if request.user_id != user_id or request.chat_id != chat_id:
                    return SelectionResult(SelectionOutcome.NOT_OWNER)
                if (
                    request.state is not RequestState.AWAITING_SELECTION
                    or self.active_request_by_user.get(user_id) != request_id
                    or request.preview_message_id != preview_message_id
                ):
                    return SelectionResult(SelectionOutcome.STALE, request)
                current = self.monotonic() if now is None else now
                if request.preview_expires_at is None or current >= request.preview_expires_at:
                    self._terminalize_locked(request, RequestState.EXPIRED, current)
                    return SelectionResult(SelectionOutcome.EXPIRED)
                return SelectionResult(SelectionOutcome.ACCEPTED, request)

    async def transition(
        self,
        request_id: str,
        *,
        expected: RequestState | str,
        new_state: RequestState | str,
    ) -> bool:
        expected_state = RequestState(expected)
        target = RequestState(new_state)
        allowed = {
            (RequestState.DOWNLOADING, RequestState.SENDING),
        }
        if (expected_state, target) not in allowed:
            raise ValueError("unsupported nonterminal transition")
        async with self._registry_lock:
            request = self.requests_by_id.get(request_id)
            if (
                request is None
                or request.state is not expected_state
                or self.active_request_by_user.get(request.user_id) != request_id
            ):
                return False
            request.state = target
            return True

    async def is_current(self, request_id: str, expected: RequestState | str) -> bool:
        """Publication guard for stale worker results."""
        expected_state = RequestState(expected)
        async with self._registry_lock:
            request = self.requests_by_id.get(request_id)
            return bool(
                request is not None
                and request.state is expected_state
                and self.active_request_by_user.get(request.user_id) == request_id
            )

    async def finalize(
        self,
        request_id: str,
        *,
        state: RequestState | str,
        delivery_result: DeliveryResult | None = None,
        notify: Notifier | None = None,
        now: float | None = None,
    ) -> bool:
        target = RequestState(state)
        if target not in {
            RequestState.COMPLETED,
            RequestState.FAILED,
            RequestState.EXPIRED,
            RequestState.REPLACED,
        }:
            raise ValueError("finalize requires a terminal state")
        async with self._registry_lock:
            request = self.requests_by_id.get(request_id)
            if request is None:
                return False
            request.delivery_result = delivery_result
            self._terminalize_locked(
                request, target, self.monotonic() if now is None else now
            )

        # State/capacity release precedes best-effort user notification.
        if notify is not None:
            try:
                await notify()
            except Exception:
                pass
        return True

    async def close_admission(self) -> None:
        async with self._registry_lock:
            self._closed = True

    async def prune(self, *, now: float | None = None) -> None:
        async with self._registry_lock:
            self._prune_terminal_locked(self.monotonic() if now is None else now)

    async def expire_pending(self, *, now: float | None = None) -> list[str]:
        current = self.monotonic() if now is None else now
        expired: list[str] = []
        expired_requests: list[DownloadRequest] = []
        async with self._registry_lock:
            for request in list(self.requests_by_id.values()):
                if (
                    request.state is RequestState.AWAITING_SELECTION
                    and request.preview_expires_at is not None
                    and current >= request.preview_expires_at
                ):
                    expired.append(request.request_id)
                    expired_requests.append(request)
                    self._terminalize_locked(request, RequestState.EXPIRED, current)
            self._prune_terminal_locked(current)
        for request in expired_requests:
            event("expired", request=request, level=logging.WARNING, deadline="selection",
                deadline_seconds=self.selection_seconds)
        return expired

    def terminal(self, request_id: str) -> TerminalRecord | None:
        return self.terminal_by_id.get(request_id)

    def _capacity_outcome(
        self, platform: str, *, needs_pending: bool
    ) -> AdmissionOutcome | None:
        if self.source_busy(platform):
            return AdmissionOutcome.INSTAGRAM_BUSY if platform == "instagram" else AdmissionOutcome.WORK_BUSY
        if len(self._work_reservations) >= self.max_workers:
            return AdmissionOutcome.WORK_BUSY
        if platform.lower() == "instagram" and (
            len(self._instagram_reservations) >= self.max_instagram_workers
        ):
            return AdmissionOutcome.INSTAGRAM_BUSY
        if needs_pending and len(self._pending_reservations) >= self.max_pending:
            return AdmissionOutcome.PENDING_FULL
        return None

    @staticmethod
    def _is_instagram(request: DownloadRequest) -> bool:
        return request.platform.lower() == "instagram"

    def _signal_left_checking_locked(self, request_id: str) -> None:
        event = self._left_checking.pop(request_id, None)
        if event is not None:
            event.set()

    def _terminalize_locked(
        self, request: DownloadRequest, state: RequestState, terminal_at: float
    ) -> None:
        request_id = request.request_id
        user_id = request.user_id
        chat_id = request.chat_id
        request.state = state
        self._work_reservations.discard(request_id)
        self._instagram_reservations.discard(request_id)
        self._pending_reservations.discard(request_id)
        self._signal_left_checking_locked(request_id)
        self.requests_by_id.pop(request_id, None)
        if self.active_request_by_user.get(user_id) == request_id:
            self.active_request_by_user.pop(user_id, None)
        lock_entry = self._user_locks.get(user_id)
        if (
            lock_entry is not None
            and lock_entry.references == 0
            and not lock_entry.lock.locked()
        ):
            self._user_locks.pop(user_id, None)
        confirmed_message_id = None
        if request.delivery_result is not None and request.delivery_result.status == "confirmed":
            confirmed_message_id = request.delivery_result.message_id
        self.terminal_by_id[request_id] = TerminalRecord(
            request_id=request_id,
            user_id=user_id,
            chat_id=chat_id,
            state=state,
            terminal_at=terminal_at,
            confirmed_message_id=confirmed_message_id,
        )
        self.terminal_by_id.move_to_end(request_id)
        self._prune_terminal_locked(terminal_at)

    def _prune_terminal_locked(self, now: float) -> None:
        cutoff = now - self.terminal_ttl
        while self.terminal_by_id:
            first_id = next(iter(self.terminal_by_id))
            first = self.terminal_by_id[first_id]
            if len(self.terminal_by_id) <= self.terminal_limit and first.terminal_at > cutoff:
                break
            self.terminal_by_id.popitem(last=False)

    @asynccontextmanager
    async def _user_guard(self, user_id: int) -> AsyncIterator[None]:
        async with self._registry_lock:
            entry = self._user_locks.get(user_id)
            if entry is None:
                entry = _LockEntry(asyncio.Lock())
                self._user_locks[user_id] = entry
            entry.references += 1
        await entry.lock.acquire()
        try:
            yield
        finally:
            entry.lock.release()
            async with self._registry_lock:
                entry.references -= 1
                if entry.references == 0 and user_id not in self.active_request_by_user:
                    self._user_locks.pop(user_id, None)


class WorkflowError(RuntimeError):
    pass


class WorkflowBusy(WorkflowError):
    def __init__(self, outcome: AdmissionOutcome | SelectionOutcome) -> None:
        self.outcome = outcome
        super().__init__(outcome.value)


InspectCallable = Callable[[DownloadRequest], Awaitable[InspectResult]]
PreviewCallable = Callable[[DownloadRequest, InspectResult, ChoiceSet], Awaitable[int]]
DownloadCallable = Callable[[DownloadRequest, FormatOption], Awaitable[DownloadResult]]
DeliverCallable = Callable[[DownloadRequest, DownloadResult], Awaitable[DeliveryResult]]
StatusCallable = Callable[[DownloadRequest, str], Awaitable[Any]]
CleanupCallable = Callable[[DownloadRequest], Awaitable[Any]]


# The route kinds a resolved short link may name, per platform (004; 009 research R4).
_SHORT_LINK_ITEM_KINDS = {platform: rule.route_kinds for platform, rule in SHORT_LINK_RULES.items()}


def _bind_identity(request: DownloadRequest, result: InspectResult) -> bool:
    """Check that inspection describes the requested media, rebinding a resolved short link.

    A LinkedIn or SoundCloud short link names no item until the worker resolves it, so its
    request adopts the identity that inspection returns. Every other request keeps a strict
    equality check. Returns whether the request was rebound.
    """
    from openmedia.sources import SourceAdapterError, recognize_source_url

    short = recognize_source_url(request.source_url)
    if short.route_kind == "short_link":
        try:
            route = recognize_source_url(result.metadata.canonical_url)
        except SourceAdapterError as exc:
            raise WorkflowError("inspection returned a different media identity") from exc
        if (
            route.platform != short.platform
            or route.route_kind not in _SHORT_LINK_ITEM_KINDS.get(short.platform, frozenset())
            or route.media_id != result.metadata.media_id
        ):
            raise WorkflowError("inspection returned a different media identity")
        request.source_url = route.canonical_url
        request.media_id = route.media_id
        return True
    if result.metadata.media_id != request.media_id:
        raise WorkflowError("inspection returned a different media identity")
    return False


class MediaWorkflow:
    """Small orchestration layer for the inspect → choose → download → send journey."""

    def __init__(
        self,
        registry: RequestRegistry,
        *,
        inspect: InspectCallable,
        publish_preview: PreviewCallable,
        download: DownloadCallable,
        deliver: DeliverCallable,
        status: StatusCallable,
        max_file_bytes: int,
        cleanup: CleanupCallable | None = None,
        notify_failure: Callable[[DownloadRequest, DeliveryResult], Awaitable[Any]] | None = None,
        inspection_seconds: float = 60,
        reap_reserve: float = 5,
    ) -> None:
        self.registry = registry
        self._inspect = inspect
        self._publish_preview = publish_preview
        self._download = download
        self._deliver = deliver
        self._status = status
        self._cleanup = cleanup
        self.max_file_bytes = max_file_bytes
        self.notify_failure = notify_failure
        self.inspection_seconds = inspection_seconds
        self.reap_reserve = reap_reserve

    async def submit(
        self,
        *,
        user_id: int,
        chat_id: int,
        text: str,
        chat_type: str,
        links: tuple[str, ...] | None = None,
    ) -> DownloadRequest:
        from openmedia.bot import parse_link_message

        # The handler passes the links it already extracted from Telegram entities, so the
        # workflow validates exactly what the handler accepted rather than re-reading text.
        route = parse_link_message(text, chat_type=chat_type, links=links)
        request = self.registry.new_request(
            user_id=user_id,
            chat_id=chat_id,
            source_url=route.canonical_url,
            platform=route.platform,
            media_id=route.media_id,
        )
        # The only entry that carries the link and Telegram identifiers (002 research §6).
        event("received", request=request, source_url=request.source_url,
            chat_id=request.chat_id, user_id=request.user_id)
        admission = await self.registry.admit(request)
        if admission.outcome not in {AdmissionOutcome.ADMITTED, AdmissionOutcome.REPLACED}:
            event("rejected", request=request, level=logging.WARNING, outcome=admission.outcome.value)
            raise WorkflowBusy(admission.outcome)
        try:
            async with asyncio.timeout(max(0, request.created_at + self.inspection_seconds - self.reap_reserve - self.registry.monotonic())):
                await self._status(request, "checking")
                event("inspection_started", request=request)
                result = await self._inspect(request)
                rebound = _bind_identity(request, result)
                choice_set = choose(
                    result.options,
                    media_kind=result.metadata.media_kind,
                    max_file_bytes=self.max_file_bytes,
                )
                if not choice_set.options:
                    from openmedia.sources import ErrorCategory, SourceAdapterError

                    if result.metadata.media_kind == MediaKind.AUDIO:
                        category = (ErrorCategory.TOO_LARGE
                            if choice_set.missing.get(ChoiceKind.AUDIO) == "too_large"
                            else ErrorCategory.NO_NATIVE_AUDIO)
                    else:
                        category = (ErrorCategory.TOO_LARGE
                            if "too_large" in choice_set.missing.values()
                            or _image_too_large(result, self.max_file_bytes)
                            else ErrorCategory.NO_FORMATS)
                    raise SourceAdapterError(category, stage="checking")
                # A resolved short link records the query-free post address it now points at.
                resolution = ({"resolution": "resolved", "resolved_url": request.source_url}
                    if rebound else {})
                event("inspection_finished", request=request, outcome="ok",
                    options=len(result.options),
                    choices=_kinds(choice_set), **resolution)
                claimed: FormatOption | None = None
                if result.metadata.media_kind == MediaKind.IMAGE:
                    # A picture has no card: the `Checking link…` message carries the status
                    # (contracts/telegram-bot.md "Automatic delivery", FR-008).
                    if request.status_message_id is None:
                        raise WorkflowError("picture request has no status message to claim on")
                    preview_message_id = request.status_message_id
                else:
                    preview_message_id = await self._publish_preview(request, result, choice_set)
                if choice_set.automatic:
                    # One possible choice: publish and claim atomically, no tap (research R8).
                    selection = await self.registry.publish_and_claim(
                        request.request_id,
                        metadata=result.metadata,
                        options=choice_set.options,
                        preview_message_id=preview_message_id,
                    )
                    if selection.outcome is not SelectionOutcome.ACCEPTED or selection.option is None:
                        raise WorkflowError("request changed before automatic claim")
                    claimed = selection.option
                else:
                    published = await self.registry.publish_preview(
                        request.request_id,
                        metadata=result.metadata,
                        options=choice_set.options,
                        preview_message_id=preview_message_id,
                    )
                    if not published:
                        raise WorkflowError("request was replaced before preview publication")
                await self._run_cleanup(request)
        except BaseException as exc:
            await self._run_cleanup(request)
            await self._fail(request, exc, "checking")
            raise
        if claimed is not None:
            # Outside the inspection deadline: the claimed download runs under its own
            # processing deadline, exactly like a tapped choice.
            await self.process_claimed(request, claimed, automatic=True)
        return request

    async def select(
        self,
        *,
        request_id: str,
        user_id: int,
        chat_id: int,
        preview_message_id: int,
        option_id: int,
    ) -> DeliveryResult:
        selection = await self.registry.claim_selection(
            request_id,
            user_id=user_id,
            chat_id=chat_id,
            preview_message_id=preview_message_id,
            option_id=option_id,
        )
        if selection.outcome is not SelectionOutcome.ACCEPTED:
            raise WorkflowBusy(selection.outcome)
        assert selection.request is not None
        assert selection.option is not None
        return await self.process_claimed(selection.request, selection.option)

    async def process_claimed(
        self,
        request: DownloadRequest,
        option: FormatOption,
        *,
        automatic: bool = False,
    ) -> DeliveryResult:
        """Continue a selection already claimed atomically, by a tap or automatically."""
        request_id = request.request_id
        event("selection", request=request, option_id=option.option_id, automatic=automatic)
        try:
            async with asyncio.timeout(max(0, (request.processing_deadline or self.registry.monotonic()) - self.reap_reserve - self.registry.monotonic())):
                await self._status(request, "downloading")
                event("download_started", request=request, option_id=option.option_id)
                downloaded = await self._download(request, option)
                self._validate_download(request, option, downloaded)
                event("download_finished", request=request, outcome="ok", bytes=downloaded.actual_bytes)
                if not await self.registry.transition(
                    request_id,
                    expected=RequestState.DOWNLOADING,
                    new_state=RequestState.SENDING,
                ):
                    raise WorkflowError("download result belongs to a stale request")
                await self._status(request, "sending")
                event("send_started", request=request, bytes=downloaded.actual_bytes)
                delivered = await self._deliver(request, downloaded)
                terminal = (
                    RequestState.COMPLETED
                    if delivered.status == "confirmed"
                    else RequestState.FAILED
                )
                await self._run_cleanup(request)
                await self.registry.finalize(
                    request_id,
                    state=terminal,
                    delivery_result=delivered,
                )
                if delivered.status != "confirmed":
                    return await self._notify(request, delivered)
        except BaseException as exc:
            stage = "sending" if request.state is RequestState.SENDING else "downloading"
            await self._run_cleanup(request)
            failed = await self._fail(request, exc, stage)
            if self.notify_failure is not None and not isinstance(exc, asyncio.CancelledError):
                return failed
            raise
        # Outside the guarded block: the request is already COMPLETED, so a failed or slow
        # `sent.` edit is best effort and never changes the terminal state (003 "Stage text").
        try:
            async with asyncio.timeout(5):
                await self._status(request, "completed")
        except Exception:
            pass
        return delivered

    async def _fail(self, request: DownloadRequest, exc: BaseException, stage: str) -> DeliveryResult:
        from openmedia.bot import failure_next_step
        from openmedia.sources import ErrorCategory
        from openmedia.workers import WorkerTimeout
        category = getattr(exc, "category", "internal")
        if isinstance(exc, (TimeoutError, WorkerTimeout)):
            category = "timeout"
        if isinstance(exc, OSError) and exc.errno == 28:
            category = "storage_exhausted"
        try:
            category = ErrorCategory(category).value
        except ValueError:
            category = "internal"
        unknown = stage == "sending" and isinstance(exc, (TimeoutError, asyncio.CancelledError))
        result = DeliveryResult(status="unknown" if unknown else "failed", error_category=category,
            failed_stage=stage, next_step=("Check this chat before submitting the link again." if unknown
                else failure_next_step(category, stage=stage, platform=request.platform)))
        self._record_failure(request, exc, stage, result)
        await self.registry.finalize(request.request_id, state=RequestState.FAILED, delivery_result=result)
        if not isinstance(exc, asyncio.CancelledError):
            result = await self._notify(request, result)
        return result

    def _record_failure(
        self, request: DownloadRequest, exc: BaseException, stage: str, result: DeliveryResult
    ) -> None:
        finished = {"checking": "inspection_finished", "downloading": "download_finished"}
        fields: dict[str, Any] = {}
        if result.error_category == "timeout":
            fields = ({"deadline": "inspection", "deadline_seconds": self.inspection_seconds}
                if stage == "checking"
                else {"deadline": "processing", "deadline_seconds": self.registry.processing_seconds})
        cancelled = isinstance(exc, asyncio.CancelledError)
        # A short link that failed to resolve names its resolution outcome (004 R8).
        detail = getattr(exc, "detail", None)
        if isinstance(detail, str) and detail in RESOLUTION_FAILURES:
            fields["resolution"] = detail
        event(finished.get(stage, "delivery"), request=request,
            level=logging.WARNING if cancelled else logging.ERROR,
            outcome="cancelled" if cancelled else str(result.status),
            error_category=result.error_category, failed_stage=stage,
            worker_output=getattr(exc, "worker_output", None),
            exc_info=(type(exc), exc, exc.__traceback__), **fields)

    async def _notify(self, request: DownloadRequest, result: DeliveryResult) -> DeliveryResult:
        if self.notify_failure is not None:
            try:
                async with asyncio.timeout(5):
                    await self.notify_failure(request, result)
                result = replace(result, notification_sent=True)
            except Exception:
                pass
        request.delivery_result = result
        return result

    async def _run_cleanup(self, request: DownloadRequest) -> None:
        if self._cleanup is None:
            return
        try:
            await self._cleanup(request)
        except Exception:
            # Final state and capacity release never depend on cleanup success; the runtime
            # sweeper retries leftovers every 60 seconds and at startup.
            return

    @staticmethod
    def _validate_download(
        request: DownloadRequest, option: FormatOption, result: DownloadResult
    ) -> None:
        if (
            result.media_id != request.media_id
            or result.source_format_id != option.source_format_id
            or str(result.media_type) != option.media_type.value
            or result.extension.lower().removeprefix(".") != option.extension
            or result.mime_type != option.mime_type
        ):
            raise WorkflowError("downloaded output does not match the selected option")
        try:
            actual = result.path.stat().st_size
        except OSError as exc:
            raise WorkflowError("downloaded output is unavailable") from exc
        if actual != result.actual_bytes:
            raise WorkflowError("downloaded output byte count changed")


def _image_too_large(result: InspectResult, max_file_bytes: int) -> bool:
    """A picture post whose only reason for an empty ChoiceSet is the delivery limit.

    ``ChoiceSet.missing`` never names ``image`` (data-model.md), so the 001 ``too_large``
    meaning for pictures is read from the inspected options themselves.
    """
    if result.metadata.media_kind != MediaKind.IMAGE:
        return False
    return any(
        option.media_type == "image"
        and option.availability == "selectable"
        and option.size_bytes is not None
        and option.size_bytes > max_file_bytes
        for option in result.options
    )


def _kinds(choice_set: ChoiceSet) -> list[str]:
    from openmedia.choices import kind_of

    return [kind_of(option).value for option in choice_set.options]


class ParentRateController:
    """Bounded process-owned cooldown state shared across short-lived workers."""

    def __init__(self, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.monotonic = monotonic
        self._lock = asyncio.Lock()
        self._cooldown_until: dict[str, float] = {}
        self._last_request: dict[tuple[str, str], float] = {}

    def is_cooling_down(self, platform: str) -> bool:
        return self._cooldown_until.get(platform, 0) > self.monotonic()

    async def handle_request(self, event: dict[str, Any]) -> dict[str, Any]:
        platform = str(event.get("platform", ""))
        request_class = str(event.get("request_class", ""))
        deadline = float(event.get("deadline", 0))
        now = self.monotonic()
        async with self._lock:
            self._prune(now)
            delay = max(0.0, self._cooldown_until.get(platform, 0.0) - now)
            if platform == "instagram":
                delay = max(
                    delay,
                    1.0 - (now - self._last_request.get((platform, request_class), -10.0)),
                )
            if now + delay >= deadline:
                return {"allowed": False, "delay": 0}
            self._last_request[(platform, request_class)] = now + delay
            return {"allowed": True, "delay": delay}

    async def handle_limited(self, event: dict[str, Any]) -> None:
        platform = str(event.get("platform", ""))
        retry = event.get("retry_after")
        try:
            seconds = float(retry) if retry is not None else 60.0
        except (TypeError, ValueError):
            seconds = 60.0
        seconds = min(max(seconds, 0.0), 900.0)
        async with self._lock:
            self._cooldown_until[platform] = max(
                self._cooldown_until.get(platform, 0.0), self.monotonic() + seconds
            )

    def _prune(self, now: float) -> None:
        self._cooldown_until = {
            key: value for key, value in self._cooldown_until.items() if value > now
        }
        self._last_request = {
            key: value for key, value in self._last_request.items() if now - value < 900
        }
