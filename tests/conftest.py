# Import pandaprosumer in the pytest-xdist controller process too: it rebuilds each warning a worker
# emits by importing its module, and concurrent first imports of pandaprosumer.controller.models deadlock.
import pandaprosumer.controller.models  # noqa: F401
