"""Synthetic audit of authorization decisions. This package never contacts a real site."""

from .inference import predict

__all__ = ["predict", "run", "run_v2"]


def run(seed=224, revision="unknown"):
    """Keep scikit-learn and its dependencies off the web request path."""
    from .experiment import run as experiment

    return experiment(seed, revision)


def run_v2(seed=8601, revision="unknown"):
    """Run the independent second protocol, leaving the first experiment reproducible."""
    from .v2.study import run as experiment

    return experiment(seed, revision)
