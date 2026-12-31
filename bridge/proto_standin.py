"""Test helper: stand-in protobuf messages built from the vendored .proto.

Lets bridge/test_server.py run the live converter where grpcio and
protobuf are not installed. It reads the real schema, so a field the
schema does not have fails the test just as protobuf would, and
HasField() refuses plain proto3 scalars for the same reason. It does
not serialise anything and is never imported by the bridge.
"""

import re

_SCALARS = {"string": "", "bool": False, "float": 0.0, "double": 0.0,
            "int32": 0, "int64": 0, "uint32": 0, "uint64": 0}
_PACKAGE = "sc.game.telemetry.v1."


class Enum(object):
    def __init__(self, values):
        self.values = values

    def Name(self, number):
        for name, num in self.values.items():
            if num == number:
                return name
        raise ValueError("no enum value %r" % number)


class Message(object):
    FIELDS = {}     # name -> (label, type name)
    SCHEMA = None

    def __init__(self, **kwargs):
        self._set = {}
        for name, value in kwargs.items():
            if name not in self.FIELDS:
                raise ValueError("no field %s" % name)
            self._set[name] = value

    def __getattr__(self, name):
        if name.startswith("_") or name not in self.FIELDS:
            raise AttributeError(name)
        if name in self._set:
            return self._set[name]
        label, ftype = self.FIELDS[name]
        if label == "repeated":
            return []
        if ftype in _SCALARS:
            return _SCALARS[ftype]
        kind = self.SCHEMA[ftype]
        return 0 if isinstance(kind, Enum) else kind()

    def HasField(self, name):
        label, ftype = self.FIELDS[name]
        is_msg = ftype not in _SCALARS and \
            not isinstance(self.SCHEMA[ftype], Enum)
        if label == "repeated" or (label != "optional" and not is_msg):
            raise ValueError("%s has no presence" % name)
        return name in self._set


class Module(object):
    pass


def load(*paths):
    """Parse .proto files into an object shaped like types_pb2."""
    schema, module = {}, Module()
    token = re.compile(
        r"(message|enum)\s+(\w+)\s*\{|(\})|"
        r"(?:(optional|repeated)\s+)?([\w.]+)\s+(\w+)\s*=\s*(\d+)\s*;|"
        r"(\w+)\s*=\s*(\d+)\s*;")
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            text = re.sub(r"//[^\n]*", "", fh.read())
        text = re.sub(r"service\s+\w+\s*\{.*?\n\}", "", text, flags=re.S)
        stack = []
        for m in token.finditer(text):
            if m.group(1):
                full = ".".join([s[0] for s in stack] + [m.group(2)])
                made = Enum({}) if m.group(1) == "enum" else \
                    type(m.group(2), (Message,),
                         {"FIELDS": {}, "SCHEMA": schema})
                schema[full] = made
                setattr(stack[-1][1] if stack else module,
                        m.group(2), made)
                stack.append((m.group(2), made))
            elif m.group(3):
                stack.pop()
            elif m.group(6):
                ftype = m.group(5)
                if ftype.startswith(_PACKAGE):
                    ftype = ftype[len(_PACKAGE):]
                stack[-1][1].FIELDS[m.group(6)] = (m.group(4), ftype)
            elif stack and isinstance(stack[-1][1], Enum):
                number = int(m.group(9))
                stack[-1][1].values[m.group(8)] = number
                owner = stack[-2][1] if len(stack) > 1 else module
                setattr(owner, m.group(8), number)
    return module
