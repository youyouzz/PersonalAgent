"""Optional, explicit YouTube text-track read. No browser, account or persistent cache."""

from importlib.metadata import PackageNotFoundError, version
from urllib.parse import parse_qs, urlsplit


def available():
    try:
        return version("youtube-transcript-api") == "1.2.6"
    except PackageNotFoundError:
        return False


class _Stopped(Exception):
    pass


class _TextClient:
    """Constrain the optional reader to one video and three small text responses."""

    _steps = (("GET", "/watch"), ("POST", "/youtubei/v1/player"), ("GET", "/api/timedtext"))

    def __init__(self, session, video_id):
        self.session = session
        self.headers = session.headers
        self.video_id = video_id
        self.steps = iter(self._steps)

    def get(self, url):
        return self._request("GET", url)

    def post(self, url, *, json):
        return self._request("POST", url, json)

    def _request(self, method, url, body=None):
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc != "www.youtube.com"
                or next(self.steps, None) != (method, parsed.path)):
            raise _Stopped("ACCESS_RESTRICTED")
        if method == "GET":
            if parse_qs(parsed.query).get("v") != [self.video_id]:
                raise _Stopped("BAD_INPUT")
        elif body.get("videoId") != self.video_id:
            raise _Stopped("BAD_INPUT")
        self.session.cookies.clear()
        with self.session.request(method, url, json=body, allow_redirects=False,
                                  stream=True, timeout=12) as response:
            status = response.status_code
            if status == 429:
                raise _Stopped("RATE_LIMITED")
            if status in (401, 403) or 300 <= status < 400:
                raise _Stopped("ACCESS_RESTRICTED")
            if status != 200:
                raise _Stopped("NOT_FOUND" if status == 404 else "TOOL_ERROR")
            mime = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            if mime not in {"text/html", "text/xml", "text/plain", "application/xml", "application/json"}:
                raise _Stopped("TOOL_ERROR")
            data = bytearray()
            for block in response.iter_content(32768):
                data.extend(block)
                if len(data) > 4_000_000:
                    raise _Stopped("TOOL_ERROR")
            if b'action="https://consent.youtube.com/' in data or b'class="g-recaptcha"' in data:
                raise _Stopped("ACCESS_RESTRICTED")
            # The library needs just status, text and json. Never follow consent flows.
            response._content = bytes(data)
            return response


def fetch(target):
    """Return a single existing track or a public error code. Never relay raw exceptions."""
    if not available():
        return {"error": "TOOL_UNAVAILABLE"}
    video_id = parse_qs(urlsplit(target).query)["v"][0]
    try:
        import requests
        import youtube_transcript_api as yt
    except ImportError:
        return {"error": "TOOL_UNAVAILABLE"}
    try:
        with requests.Session() as session:
            session.trust_env = False  # No .netrc or inherited proxy credentials.
            api = yt.YouTubeTranscriptApi(http_client=_TextClient(session, video_id))
            tracks = api.list(video_id)
            try:
                track = tracks.find_transcript(["zh-Hans", "zh-CN", "zh", "zh-Hant", "en"])
            except yt.NoTranscriptFound:
                track = next(iter(tracks), None)
            if track is None:
                return {"error": "NO_CONTENT"}
            result = track.fetch()
            if result.video_id != video_id:
                return {"error": "BAD_INPUT"}
            return {"url": target, "lang": result.language_code,
                    "track": "auto" if result.is_generated else "uploaded",
                    "subtitles": [{"start": cue.start, "end": round(cue.start + cue.duration, 3),
                                   "text": cue.text} for cue in result]}
    except _Stopped as exc:
        return {"error": exc.args[0]}
    except (yt.TranscriptsDisabled, yt.NoTranscriptFound):
        return {"error": "NO_CONTENT"}
    except yt.VideoUnavailable:
        return {"error": "NOT_FOUND"}
    except (yt.AgeRestricted, yt.RequestBlocked, yt.VideoUnplayable, yt.PoTokenRequired, yt.CookieError):
        return {"error": "ACCESS_RESTRICTED"}
    except requests.Timeout:
        return {"error": "TIMEOUT"}
    except Exception:  # Third-party errors may embed signed URLs or response bodies.
        return {"error": "TOOL_ERROR"}
