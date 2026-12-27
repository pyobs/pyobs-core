# Plan: `LatestImageServer`, the latest image of a camera as JPEG via HTTP

Status: phase 1 implemented and released in 2.57.0 (2026-12-27), image kept over a restart since 2.58.0. Step 5 in progress, 6 open. Issue: [#1275](https://github.com/pyobs/pyobs-core/issues/1275).

Repos: pyobs-core (steps 1-4), MONET/IAG site configs (5). The app side has its own plan in pyobs-web-client,
`specs/plans/2026-12-27-latest-image-module.md`, and uses the HTTP interface defined here.

Facts are marked **[v]** (verified in code, 2026-12-27) or **[i]** (inferred, not checked).

## Summary

A module that listens to `NewImageEvent` of given cameras, renders the newest image as a JPEG, and serves it with a small
JSON description. It sits behind the site's reverse proxy, which does TLS and, if a site wants it, the login. First user is the
overview of a site in pyobs-web-client, which gets the image from pyobs-archive today.

## Decided (Tim, 2026-12-27)

- Public or with login is a choice per site.
- Images first, spectra (`NewSpectrumEvent`) are a second phase.
- Image types are configurable, default `object`.
- The app asks this module first, then the archive.

## HTTP interface

Read-only, relative to where the proxy mounts it.

| Request | Answer |
|---|---|
| `GET latest.json` | Description of the latest image, 404 if there is none yet |
| `GET <id>.jpg` | The image with this `id`. The last two are kept, otherwise 404 |
| `GET latest.jpg` | The latest image, for browsers and other pages |
| `GET` the path itself | Redirect to `latest.jpg` |

```json
{
  "id": "3f9c1a7be204",
  "type": "object",
  "time": "2026-12-27T03:14:07.120Z",
  "object": "M51",
  "filter": "V",
  "exposure": 60.0
}
```

- `id` is a hash of the VFS filename and `time`, since a camera may always use the same filename. A client only loads the image if the `id` is another one.
- The image is asked for by `id`, not as `latest.jpg`: a new exposure between the two requests would otherwise put the
  description of one image below another. Keeping two covers that moment.
- `time` is `DATE-OBS` in UTC, with the `Z`. `object`, `filter` and `exposure` are `null` if the header doesn't have them.
- `latest.json` and `latest.jpg`: `Cache-Control: no-cache`. `<id>.jpg` never changes: `private, max-age=86400, immutable`.
- `Access-Control-Allow-Origin: *`, as in `HttpFileCache` **[v]**.
- No VFS paths or file names in the answers, since a site may make them public.
- Fields may be added later. Clients ignore what they don't know.

## Module

```yaml
class: pyobs.modules.image.LatestImageServer
sources: camera            # or a list, or leave out for all
image_types: [object]      # default
port: 37080
host: localhost            # default, 0.0.0.0 if the proxy runs in a container or on another host
size: 800                  # longest side in pixels, images are never enlarged
quality: 85
```

- **Events:** as in `ImageWriter` **[v]**: `register_event(NewImageEvent, ...)`, filter by `sources`, the work runs in a
  background task.
- **Only the newest counts:** one pending slot instead of a queue. During a fast series, images in between are skipped.
- **Image type:** from the event, which may have none **[v]**. Then from `IMAGETYP` in the header, after the download.
- **Reduced images** are taken like any other. Whoever wants only raw ones sets `sources` to the camera.
- **Errors:** a missing file or a failed rendering is logged, the last image stays.
- **HTTP server** starts in `open()`, not with the first image, so the proxy gets a 404 instead of no answer.
- **Restart:** shows the last image again (added after 2.57.0, which started empty). JPEG and description are stored in one
  file, `/pyobs/modules/<module name>/latestimage.json` in the VFS. An image that `sources` or `image_types` don't include
  anymore is not shown.

### Rendering

In a function of its own, `render_preview(image, size, quality) -> bytes` in `pyobs/utils/preview.py`:

1. Cut to `TRIMSEC`. Not with `Image.trim()`: it copies everything, refuses images with a catalog, and cuts colour images along the
   wrong axes **[v]**.
2. `stretch_to_uint8` with `StretchParams(cuts="percentile", lo=5, hi=95, scale=...)` **[v]**, the same cuts as the archive's
   preview, so both sources look alike. They are
   calculated before binning, which reduces the noise. `scale` is the largest integer factor that stays above `size`, Pillow does the rest.
3. Row order flipped: FITS has the first row at the bottom, Pillow at the top. `PillowHelper.from_image` doesn't flip **[v]**.
4. Colour images have the colour as first axis **[v]**, `stretch_to_uint8` wants it last.
5. NaN pixels become black, before binning, so that one doesn't spoil its whole block. `compute_cuts` ignores them **[v]**, but the cast to `uint8` doesn't handle them.

Parsing, stretching and encoding run in a thread (`run_in_executor`), see
`../steering/blocking-sdk-calls-must-not-run-on-the-event-loop.md`. `vfs.read_image` parses the FITS file on the event loop **[v]**, so the
module reads the bytes through the VFS and calls `Image.from_bytes` in the thread.

## Access

The module has no login and says so in its docs. With `host: localhost` nothing is reachable without the proxy.

- **Public:** a plain `proxy_pass`, like the webcams.
- **With login:** nginx's `auth_request` asks a service of the site that already checks the Keycloak token, e.g. the portal's
  `api/me/`, which only answers a user who is logged in **[v]**. nginx passes the `Authorization` header on to it **[v]**. Then neither the module nor the proxy has to check tokens:

```nginx
location /latest-image/ {
    auth_request /_auth;                      # leave out for public
    proxy_pass http://127.0.0.1:37080/;
}
location = /_auth {
    internal;
    proxy_pass http://localhost:8097/api/me/; # the portal, port as at MONET North
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_pass_request_body off;
    proxy_set_header Content-Length "";
}
```

  Tested with nginx in front of the module and a stand-in for the portal, not yet with a real portal and Keycloak token. Who gets in is then the portal's group. Projects are not checked: everyone with access sees the
  latest image of any project.

## Alternatives considered

- **Extending the `HttpServer` image processor**: rejected. It needs a pipeline around it, starts the server with the first image,
  has no description and sends the pixel values unstretched **[v]**. It could use `render_preview` later.
- **Extending `Kiosk`**: rejected, it takes exposures itself **[v]**.
- **Checking tokens in the module**: rejected. Core would need a JWT library and Keycloak settings for something the proxy can do.
- **Writing a JPEG file that nginx serves**: the least code, but image and description are two files that can disagree, and it only
  works if module and proxy share a disk.

## Steps

- [x] **1. `render_preview`** with tests: size and aspect ratio, not enlarged, orientation, NaN, constant image, colour, `TRIMSEC`.
- [x] **2. Module** with tests: source and type filter, type from the header, only the newest is rendered, 404 before the first image,
      `id` of the last two, headers missing, failed download keeps the last image, no file name in any answer.
- [x] **3. Docs:** `docs/source/modules/pyobs.modules.image.rst`, with both proxy setups. CHANGELOG.
- [x] **4. Measure** with a 4k frame: time from the event to the served JPEG, and event loop delay. Synthetic 4096x4096 frame, without
      download: 0.2 to 0.4 s, event loop delayed by at most 36 ms. A real frame over the VFS follows in step 5.
- [ ] **5. First site:** module config, proxy, then the `pyobs.json` entry from the app's plan. Test the login setup before other
      sites copy it.

Phase 2, own go-ahead:

- [ ] **6. Spectra:** `NewSpectrumEvent`, a plot of flux over wavelength, `"type": "spectrum"`. The interface stays the same. To decide:
      matplotlib isn't a direct dependency of core **[v]**, so add it as an extra or draw with Pillow.

## Open questions

1. **First site?** Recommendation: MONET North. It has an archive to compare with and to fall back on.
2. **Public or login there?** Affects step 5 only.
3. **Several cameras at one site:** one module shows the newest image of all its `sources`. One image per camera would need one module
   each, and the app shows only one. Recommendation: leave it at that.
