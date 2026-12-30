"""Bounded, invocation-local lexical input reuse; never evidence authority.

Each independent reader compiles its own index with its own complete parser.
Only offsets into identical source bytes are reused; projection/qualification
results and cross-process caches do not live here.
"""
from array import array
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import sys

_session = ContextVar('textmap_input_session', default=None)


class LexicalIndex:
    def __init__(self):
        self.text = ''
        self.keys = {}
        self.positions = array('I')

    def add(self, ordinal, key, key_start, key_end, value_start, value_end):
        if value_end >= 1 << (8 * self.positions.itemsize):
            self.positions = array('Q', self.positions)
        self.keys[key] = ordinal
        self.positions.extend((key_start, key_end, value_start, value_end))

    def selected(self, wanted, raw):
        text = self.text
        for ordinal, key in sorted((self.keys[k], k) for k in wanted if k in self.keys):
            if text is None:
                # Offsets refer to decoded characters, including JSON escapes.
                # Only decode a matching file, from the same digest-checked bytes.
                text = raw.decode('utf-8-sig')
            a, b, c, d = self.positions[ordinal*4:ordinal*4+4]
            yield ordinal, key, text[a:b], text[c:d]

    def size(self):
        return (sys.getsizeof(self.text) + sys.getsizeof(self.keys)
                + sys.getsizeof(self.positions) + sys.getsizeof(self)
                + sum(sys.getsizeof(k)+sys.getsizeof(v) for k, v in self.keys.items()))


@contextmanager
def textmap_session(megabytes=1024):
    if type(megabytes) is not int or not 0 <= megabytes <= 1024:
        raise ValueError('TextMap cache must be 0..1024 MiB per independent reader')
    state = {'limit': megabytes*1024**2, 'readers': {}, 'hits': {}, 'misses': {}, 'peak_bytes': {}}
    token = _session.set(state)
    try:
        yield state
    finally:
        _session.reset(token)
        # Clear retained source text even if a caller keeps the statistics.
        state['readers'].clear()


def release_indexes():
    """Keep the session metrics, but release the input before core assembly."""
    state = _session.get()
    if state is not None:
        state['readers'].clear()


def cached_index(reader, raw, compile_index):
    state = _session.get()
    if state is None or not state['limit']:
        return None
    key = hashlib.sha256(raw).digest()
    entries = state['readers'].setdefault(reader, OrderedDict())
    if key in entries:
        state['hits'][reader] = state['hits'].get(reader, 0)+1
        entries.move_to_end(key)
        return entries[key][0]
    state['misses'][reader] = state['misses'].get(reader, 0)+1
    index = compile_index()  # Exceptions never register an incomplete input.
    if len(raw) > state['limit']:
        return index
    if state['limit'] <= 512 * 1024**2:
        # Keep both readers' full key maps within a smaller budget without
        # retaining the multi-byte Unicode buffers for every locale.
        index.text = None
    size = index.size() + sys.getsizeof(key) + 256
    if size <= state['limit']:
        while entries and sum(v[1] for v in entries.values())+size > state['limit']:
            entries.popitem(last=False)
        entries[key] = index, size
        state['peak_bytes'][reader] = max(state['peak_bytes'].get(reader, 0),
                                         sum(v[1] for v in entries.values()))
    return index
