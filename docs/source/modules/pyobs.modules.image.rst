Image operations (pyobs.modules.image)
--------------------------------------

.. automodule:: pyobs.modules.image

ImageWatcher
^^^^^^^^^^^^

.. autoclass:: pyobs.modules.image.ImageWatcher
   :members:
   :show-inheritance:

ImageWatcherCamera
^^^^^^^^^^^^^^^^^^

.. autoclass:: pyobs.modules.image.ImageWatcherCamera
   :members:
   :show-inheritance:

ImageWriter
^^^^^^^^^^^

.. autoclass:: pyobs.modules.image.ImageWriter
   :members:
   :show-inheritance:

LatestImageServer
^^^^^^^^^^^^^^^^^

.. autoclass:: pyobs.modules.image.LatestImageServer
   :members:
   :show-inheritance:

Show the latest science image of one camera:

.. code-block:: yaml

   class: pyobs.modules.image.LatestImageServer
   sources: camera
   port: 37080

The latest image is stored below the VFS root ``pyobs``, which is ``/opt/pyobs/storage/`` by default, so it is there again after a restart.

The module has no login of its own. A reverse proxy decides who can see the images. With nginx, for everyone:

.. code-block:: nginx

   location /latest-image/ {
       proxy_pass http://127.0.0.1:37080/;
   }

Or only with a login: nginx asks another service that already checks it, and only passes the request on if that one accepts it. Here that
is a pyobs-portal on the same host, so everyone who may use the portal can see the images:

.. code-block:: nginx

   location /latest-image/ {
       auth_request /latest-image-auth;
       proxy_pass http://127.0.0.1:37080/;
   }

   location = /latest-image-auth {
       internal;
       proxy_pass http://127.0.0.1:8000/api/me/;
       proxy_pass_request_body off;
       proxy_set_header Content-Length "";
       proxy_set_header Host $host;
       proxy_set_header X-Forwarded-Proto $scheme;
   }

If nginx runs in a container or on another host, set ``host: 0.0.0.0``, and make sure that nobody else can reach the port.

Pipeline
^^^^^^^^

.. autoclass:: pyobs.modules.image.Pipeline
   :members:
   :show-inheritance:

Seeing
^^^^^^

.. autoclass:: pyobs.modules.image.Seeing
   :members:
   :show-inheritance:

