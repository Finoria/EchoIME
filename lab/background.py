"""Reuse the application worker with the lab model folder."""

from cascade import load

from echo_dual import Background as Worker


class Background(Worker):
    def __init__(self, fast_factory=lambda: load("8m"), **kwargs):
        super().__init__(fast_factory, **kwargs)
