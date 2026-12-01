# `InfluxPublisher` and `BufferedPublisher`

Status: implemented (2026-12-01), core 2.36.0.

Repos: pyobs-core (the publishers), pyobs-allsky-cloudcover (replaces its measurement log with them).

Plan: `../plans/2026-12-01-influx-buffered-publisher.md`.

## Problem

pyobs-allsky-cloudcover writes one InfluxDB point per image through its own `MeasurementLogger`: a queue that
never blocks the caller, exponential backoff while the database is down, and drop-oldest when the queue is full.
Core already has `pyobs.utils.publisher` (`await publisher(**kwargs)`, used by `Seeing` and others) but nothing
for InfluxDB and nothing that buffers. Moving both into core lets cloudcover drop its copy and gives `Seeing` and
other modules InfluxDB output through the `publisher` option they already have.

## Decision

Two publishers, composed in the config:

```yaml
publisher:
  class: pyobs.utils.publisher.BufferedPublisher
  publisher:
    class: pyobs.utils.publisher.InfluxPublisher
    url: ...
    measurement: cloudcover
```

### Point time: `time` keyword

`Publisher.__call__(**kwargs)` has no time. `InfluxPublisher` takes the reserved keyword `time` as the point time
and doesn't write it as a field. It accepts `Time`, `datetime` (naive is UTC) or a string astropy parses (`isot`).
Without `time`, the server sets it.

- `Seeing` already passes `time=Time.now().isot`; `CsvPublisher` and `LogPublisher` keep it as a column, so no
  other publisher changes.
- The rejected alternative, a `time` parameter on the base class, changes every subclass signature for the same
  result.
- `Acquisition`, `FlatField`, `FocusModel` and `ApplyOffsets` pass `datetime=` and only write CSV. A configurable
  key can come when one of them needs InfluxDB.

### Field types

`None` is skipped, `bool` and `str` are kept, all other numbers (numpy included) become `float`, anything else
raises `TypeError` before any I/O. InfluxDB fixes a field's type with its first point and rejects an int after
floats, so writing all numbers as float avoids conflicts. A call without fields writes nothing.

### Errors

`InfluxPublisher` writes synchronously in a worker thread and raises on failure. An `ApiException` with HTTP 400
or 422 (the point itself is invalid, e.g. a field type conflict) becomes `ValueError`; everything else (401, 5xx,
connection errors) passes through.

`BufferedPublisher` drops a point whose write raises `TypeError` or `ValueError` and retries on anything else.
Without that, one point the database always rejects would block the queue until `max_queue` newer points push it
out (cloudcover's logger behaves like that).

### Queue

- A call copies the kwargs into a deque and returns; it never awaits I/O and never raises.
- A background task (added in `__init__`, started on `open()`) writes the head of the queue. Backoff from
  `retry_min` doubling to `retry_max`; "works again" is logged after a recovery.
- Above `max_queue` (default 10000, about a week at one point a minute) the oldest point is dropped.
- The queue is in memory. Points still queued when the process ends are lost, same as in cloudcover.
- `close()` waits up to `flush_timeout` for the queue to drain, unless the last write failed (then waiting is
  pointless), logs how many points are lost, stops the worker and only then closes the inner publisher, so the
  worker never writes through a closed client.
- A `BufferedPublisher` that is never opened only queues. It warns once on the first call. Modules that build
  `CsvPublisher(...)` directly instead of through `add_child_object` would hit this if they switched.

### Optional dependency

`influxdb-client` stays out of the base dependencies: it is imported in `InfluxPublisher.__init__` and the
methods, with a hint on `ImportError`. New extra `influx` (also in `full`). The package is importable without
pandas and influxdb-client, checked by a test that blocks both (CI installs all extras, so it wouldn't notice
otherwise).

## Consequences

- Cloudcover's `MeasurementLogger` and `Influx` strategy can be deleted (plan steps 6 and 7).
- An unbuffered `InfluxPublisher` delays the caller by up to its `timeout` per call and raises when the database is
  down. The docs recommend the wrapper; nothing enforces it.
- No static tags and no configurable time key (left out until needed, both can be added without breaking configs).

## Alternatives

- **Buffering inside `InfluxPublisher`.** Simpler config, but CSV or HTTP publishers on a network share would want
  the same, so it's a wrapper.
- **influxdb-client's own batching `write_api`.** It retries in its own thread pool with its own callbacks, but
  doesn't drop rejected points per point, logs in its own way, and its queue size and lifecycle don't map onto
  pyobs `open`/`close`.
