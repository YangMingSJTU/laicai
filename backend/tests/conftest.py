"""Do not let inherited optional journals make tests write retained personal files."""

import os


def pytest_configure(config):
    # This runs before test modules import the global application. Individual
    # owned fixtures may explicitly set their own temporary root afterwards.
    config._laicai_inherited_host_journal = os.environ.pop("LAICAI_HOST_JOURNAL_ROOT", None)


def pytest_unconfigure(config):
    original = getattr(config, "_laicai_inherited_host_journal", None)
    if original is not None:
        os.environ.setdefault("LAICAI_HOST_JOURNAL_ROOT", original)
