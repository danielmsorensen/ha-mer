"""Who is charging on each socket of your chargers: the Driver rules.

Pure and in-process, like the session tracker: the coordinator feeds it the statuses it
takes and the charger detail it reads, and asks which chargers need a lookup. See CONTEXT.md.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from .driivz.const import IN_USE_STATUSES, STATUS_PREPARING
from .driivz.models import Socket, Station

# A socket's driver once its charger's detail was read in its session without a customer id:
# the session wasn't started from a Mer account (e.g. another provider's card).
DRIVER_NONE = "none"


class Drivers:
    """Statuses, pushes and charger detail in; socket -> customer id or `DRIVER_NONE` out."""

    def __init__(self) -> None:
        self._ids: dict[int, str] = {}
        # Sockets in a session whose charger detail was read since it began, found or not.
        self._looked_up: set[int] = set()
        # What the snapshot carries; replaced on every change, never mutated.
        self.answers: Mapping[int, str] = {}

    def seen(self, stations: Mapping[int, Station], pushed_ids: Mapping[int, str]) -> None:
        """Statuses taken by a poll, a command's poll or a push, with the push's ids."""
        ours = {s.id for station in stations.values() for s in station.sockets}
        self._learn({k: v for k, v in pushed_ids.items() if k in ours})
        self._forget(_free(stations.values()))
        self._answer()

    def read(self, detail: Station) -> Station:
        """A charger's detail: its ids, and a lookup for each of its sockets in session.

        Returns the detail without its ids, to keep: they live here only, and a kept
        detail's would go stale.
        """
        self._forget(_free([detail]))
        self._learn({s.id: s.customer_id for s in detail.sockets if s.customer_id})
        self._looked_up |= {s.id for s in detail.sockets if _in_session(s)}
        self._answer()
        return replace(detail, sockets=tuple(replace(s, customer_id=None) for s in detail.sockets))

    def needs_lookup(self, station: Station) -> bool:
        """Whether a session on the charger has no driver and no lookup yet.

        Its detail is where the customer id is read when no push carried it; once per
        session, found or not.
        """
        return any(_in_session(s) and s.id not in self.answers for s in station.sockets)

    def _learn(self, customer_ids: Mapping[int, str]) -> None:
        """Any id a push or detail carries; one without says nothing, as pushes mostly do."""
        self._ids = {**self._ids, **customer_ids}

    def _forget(self, socket_ids: set[int]) -> None:
        """A free socket's session is over; the next one may be anyone's."""
        self._ids = {k: v for k, v in self._ids.items() if k not in socket_ids}
        self._looked_up -= socket_ids

    def _answer(self) -> None:
        self.answers = {**dict.fromkeys(self._looked_up, DRIVER_NONE), **self._ids}


def _in_session(socket: Socket) -> bool:
    """In use past preparing: a driver has authenticated, so the portal can say who."""
    return socket.status in IN_USE_STATUSES - {STATUS_PREPARING}


def _free(stations: Iterable[Station]) -> set[int]:
    """Free is available only: a fault or out of service mid-session keeps its driver."""
    return {s.id for station in stations for s in station.sockets if s.is_available}
