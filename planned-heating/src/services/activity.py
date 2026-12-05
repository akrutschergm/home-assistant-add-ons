class Activity:
    """Tracks whether a refresh is queued or the worker is inside a run.

    The web UI and the worker share one instance on the asyncio thread.
    """

    def __init__(self) -> None:
        self.running = False
        self.refresh_queued = False

    @property
    def busy(self) -> bool:
        return self.running or self.refresh_queued

    def try_reserve_refresh(self) -> bool:
        if self.busy:
            return False
        self.refresh_queued = True
        return True

    def begin(self, manual_refresh: bool) -> None:
        self.running = True
        if manual_refresh:
            self.refresh_queued = False

    def end(self) -> None:
        self.running = False
