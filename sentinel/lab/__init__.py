"""Synthetic audit of authorization decisions. This package never contacts a real site."""

from .inference import predict

__all__ = ["predict", "run"]


def run(seed=224, revision="unknown"):
    """Keep scikit-learn and its dependencies off the web request path."""
    from .experiment import run as experiment

    return experiment(seed, revision)
