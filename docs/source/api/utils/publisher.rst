Publishers (pyobs.utils.publisher)
----------------------------------

.. automodule:: pyobs.utils.publisher

Publishers are configured like any pyobs object, e.g. for a module that takes a ``publisher`` option (like
``Seeing``). To write to InfluxDB without blocking the module when the database is slow or down, wrap the
``InfluxPublisher`` in a ``BufferedPublisher``:

.. code-block:: yaml

    publisher:
      class: pyobs.utils.publisher.BufferedPublisher
      publisher:
        class: pyobs.utils.publisher.InfluxPublisher
        url: http://influxdb:8086
        org: my-org
        bucket: my-bucket
        token: ...
        measurement: seeing

A ``time`` keyword (an ISO string, ``Time`` or ``datetime``) becomes the time of the InfluxDB point; the other
publishers write it as a column like any other value.

.. autoclass:: pyobs.utils.publisher.Publisher
   :members:
   :show-inheritance:

.. autoclass:: pyobs.utils.publisher.BufferedPublisher
   :members:
   :show-inheritance:

.. autoclass:: pyobs.utils.publisher.CsvPublisher
   :members:
   :show-inheritance:

.. autoclass:: pyobs.utils.publisher.InfluxPublisher
   :members:
   :show-inheritance:

.. autoclass:: pyobs.utils.publisher.LogPublisher
   :members:
   :show-inheritance:

.. autoclass:: pyobs.utils.publisher.MultiPublisher
   :members:
   :show-inheritance:
