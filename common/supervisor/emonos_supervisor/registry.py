"""Fixed allow-list of operations.

An operation is a plain function registered under a name. Transports (the local
Unix socket today, a remote agent or the cloud-init reader later) all call the
same registry, so adding a transport never adds an operation. There is no
generic "run this command" operation, by design.
"""

from dataclasses import dataclass
from typing import Callable, Dict


class UnknownOperation(KeyError):
    pass


class InvalidParams(ValueError):
    """The caller's parameters are not acceptable; reported as HTTP 400."""


@dataclass(frozen=True)
class Operation:
    name: str
    func: Callable[[dict], dict]
    # "read" operations only observe; "write" operations change the system.
    kind: str = "read"
    doc: str = ""


class Registry:
    def __init__(self):
        self._ops: Dict[str, Operation] = {}

    def register(self, name, kind="read"):
        if kind not in ("read", "write"):
            raise ValueError(kind)

        def decorator(func):
            if name in self._ops:
                raise ValueError(f"duplicate operation {name}")
            self._ops[name] = Operation(name, func, kind, (func.__doc__ or "").strip())
            return func

        return decorator

    def get(self, name) -> Operation:
        try:
            return self._ops[name]
        except KeyError:
            raise UnknownOperation(name) from None

    def names(self):
        return sorted(self._ops)

    def call(self, name, params=None):
        return self.get(name).func(params or {})
