# App

Pocket Journal is a Flutter app for iOS, Android and the web. Capture an observation, save it on this device and
tap it to read it again. Its theme lives in `.ux-theme/` and `lib/theme`; the journal needs no account or API.

## Run locally

    ./start.sh          # builds the web build (first time, and after a change) and serves it in the background:
                        #   READY web http://127.0.0.1:18150/
    ./stop.sh           # stops it
    ./start.sh --help   # every variable it reads

The port is `WEB_PORT` (18150). `API_BASE_URL` configures the scaffold's optional HTTP client, not journal storage.
Set these in the environment or in `.env` (`cp .env.example .env`). The log is `.run/web.log`.

On a phone or simulator:

    flutter pub get
    flutter run

## Test

    sh scripts/check.sh     # flutter analyze and flutter test (what CI runs)

## Configure

Settings are --dart-define values, listed in `.env.example`.

## Build an image

    docker build -t app .   # the web build, served by nginx-unprivileged as a non-root user on port 18150
    docker run --rm -p 18150:18150 app
