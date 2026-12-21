"""Exceptions raised by govee_local_api."""

from __future__ import annotations


class GoveeError(Exception):
    """Base class for all errors raised by this library.

    Raised directly when the operating system refuses a send: an ``OSError``
    from ``transport.sendto()`` is wrapped (and chained as ``__cause__``).
    """


class GoveeNotConnectedError(GoveeError):
    """A message could not be sent because there is no usable transport.

    Raised when the controller has no endpoints (not started or already
    cleaned up) or the only transports available are closing.
    """
