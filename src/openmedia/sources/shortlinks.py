"""Share short links resolved with one no-follow ``HEAD`` (004 research R3/R4, 009 research R4).

One rule per platform names the short host, the hosts a redirect may point at, the route kinds
it may name, and the outcome names for a destination that is outside the platform or not a
single item. A failure raises ``SourceAdapterError`` whose ``detail`` is one data-model
"ResolutionOutcome" name. Response cookies are never read and the destination is never logged.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

from openmedia.sources import (
    ErrorCategory,
    GuardedTransport,
    RateController,
    SourceAdapterError,
    recognize_source_url,
)

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_UNRESOLVED = frozenset({"not_found", "no_redirect", "too_many_redirects", "timed_out", "unreachable"})


@dataclass(frozen=True, slots=True)
class ShortLinkRule:
    platform: str
    short_host: str
    destination_hosts: frozenset[str]
    route_kinds: frozenset[str]
    outside: str
    not_item: str


RULES = {
    "linkedin": ShortLinkRule("linkedin", "lnkd.in", frozenset({"linkedin.com", "www.linkedin.com"}),
        frozenset({"post", "embed"}), "outside_linkedin", "not_a_post"),
    "soundcloud": ShortLinkRule("soundcloud", "on.soundcloud.com",
        frozenset({"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"}),
        frozenset({"audio"}), "outside_soundcloud", "not_a_track"),
}


def _resolution_error(outcome: str) -> SourceAdapterError:
    category = ErrorCategory.SHORT_LINK_UNRESOLVED if outcome in _UNRESOLVED else ErrorCategory.SHORT_LINK_NOT_POST
    return SourceAdapterError(category, stage="inspection", detail=outcome)


def resolve_short_link(
    url: str,
    *,
    platform: str,
    transport: GuardedTransport,
    rate_control: RateController,
    deadline: float,
) -> str:
    """Resolve a share short link to the query-free single-item address it redirects to.

    Exactly one anonymous ``HEAD`` is made, and its redirect is read, never followed: the
    destination is validated here without being contacted.
    """
    rule = RULES[platform]
    rate_control.acquire(platform, "metadata", deadline=deadline)
    try:
        response = transport.head(url, follow_redirects=False, deadline=deadline)
    except TimeoutError:
        # Past the overall deadline the parent reports its ordinary inspection timeout.
        if time.monotonic() < deadline:
            raise _resolution_error("timed_out") from None
        raise
    except ConnectionError:
        raise _resolution_error("unreachable") from None

    if response.status in {404, 410}:
        raise _resolution_error("not_found")
    location = response.headers.get("location")
    if response.status not in _REDIRECT_STATUSES or not location:
        raise _resolution_error("no_redirect")
    try:
        parts = urlsplit(urljoin(url, location))
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port
    except ValueError:
        raise _resolution_error(rule.outside) from None
    if host == rule.short_host:
        # Following it would be a second hop.
        raise _resolution_error("too_many_redirects")
    if (
        parts.scheme != "https"
        or host not in rule.destination_hosts
        or parts.username is not None
        or parts.password is not None
        or port not in {None, 443}
    ):
        raise _resolution_error(rule.outside)
    # Query and fragment carry only share tracking; the path keeps the item's own identity.
    resolved = urlunsplit(("https", host, parts.path, "", ""))
    try:
        route = recognize_source_url(resolved)
    except SourceAdapterError as exc:
        if exc.category is ErrorCategory.UNSUPPORTED_COLLECTION and platform == "soundcloud":
            # A set or profile is a real destination that names many tracks (009 FR-009).
            raise SourceAdapterError(ErrorCategory.UNSUPPORTED_COLLECTION, stage="inspection") from None
        raise _resolution_error(rule.not_item) from None
    if route.platform != platform or route.route_kind not in rule.route_kinds:
        raise _resolution_error(rule.not_item)
    return resolved
