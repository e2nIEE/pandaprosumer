# Import pandaprosumer in the pytest-xdist controller process too: it rebuilds each warning a worker
# emits by importing its module, and concurrent first imports of pandaprosumer.controller.models deadlock.
import pandaprosumer.controller.models  # noqa: F401

import pytest

# Detailed assertion messages in the shared test helper modules
pytest.register_assert_rewrite("tests.integrations.two_demands")
