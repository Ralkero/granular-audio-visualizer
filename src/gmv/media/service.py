"""One media-session reader for the whole application.

The diagnostic window and the song profiles read the same players through the same
``MediaMonitor`` and the same backend: there is never a second D-Bus reader, a second log
or a second selection. Nothing is read until something asks (``start``); after that it
runs until the application closes (``stop``).

Platform-neutral: which backend is opened is ``media.open_backend``'s business (MPRIS on
Linux; none elsewhere yet, and then ``problem`` says so and the monitor stays empty).
"""

from . import open_backend
from .monitor import MediaMonitor


class MediaService:
    def __init__(self, monitor=None, opener=open_backend):
        self.monitor = monitor or MediaMonitor()
        self.opener = opener
        self.backend = None
        self.problem = ""
        self.started = False

    def start(self, parent=None):
        """Begin reading media sessions, once. ``parent`` (a QObject) keeps the backend
        alive with the application's window."""
        if self.started:
            return self
        self.started = True
        self.backend, self.problem = self.opener()
        self.monitor.backend_problem = self.problem
        if self.backend is not None:
            if parent is not None:
                self.backend.setParent(parent)
            self.backend.start(self.monitor)
        return self

    def stop(self):
        if self.backend is not None:
            self.backend.stop()
            self.backend = None
