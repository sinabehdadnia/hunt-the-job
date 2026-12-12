"""URL safety for everything the pipeline fetches on its own: scheme, blocked sites, SSRF and robots.txt.

* Only http/https. No data:, file:, javascript: …
* LinkedIn, Indeed, StepStone, Glassdoor and Xing are never crawled, searched or followed (ToS / bot blocking) — use
  the paste import (`main.py --add-text`) for those postings instead. The only exception is a single posting link the
  user supplies explicitly (`allow_boards=True` in src/linkimport.py): that one page is read once (successful reads are
  cached), refusals such as login walls or bot protection are reported and never bypassed.
* Private, loopback, link-local and reserved addresses are refused (SSRF) unless explicitly allowed for local testing
  (`allow_private: true` on a career-page entry or the environment variable HUNT_ALLOW_PRIVATE_URLS=1).
* Followed links must stay on the same registrable domain as the page they were found on (or on an allow list).
* robots.txt is honoured for pages we fetch.
"""

import ipaddress
import os
import socket
import urllib.error
import urllib.request
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

BLOCKED_DOMAINS = (
    "linkedin.com", "indeed.com", "indeed.de", "stepstone.de", "stepstone.com", "glassdoor.com", "glassdoor.de",
    "xing.com",
)
# second-level suffixes under which the registrable domain has three labels (co.uk → example.co.uk)
_MULTI_LABEL_SUFFIXES = {"co.uk", "org.uk", "ac.uk", "com.au", "co.nz", "co.jp", "com.br", "co.za", "com.tr", "com.mx"}

IMPORT_HINT = ("LinkedIn, Indeed, StepStone, Glassdoor and Xing are never crawled or searched. Give a single posting "
               "link to `--discover <URL>` (one page, no login), or copy the posting text into a file and run: "
               "python main.py --add-text FILE --title \"…\" --company \"…\" [--url <posting URL>]")


class UnsafeURL(ValueError):
    pass


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().rstrip(".")


def is_blocked_host(host: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS)


def registrable_domain(host: str) -> str:
    labels = host.lower().rstrip(".").split(".")
    if len(labels) <= 2:
        return ".".join(labels)
    return ".".join(labels[-3:]) if ".".join(labels[-2:]) in _MULTI_LABEL_SUFFIXES else ".".join(labels[-2:])


def same_site(base_url: str, url: str, allowed_domains: list[str] | None = None) -> bool:
    host, base = host_of(url), host_of(base_url)
    if not host:
        return False
    if registrable_domain(host) == registrable_domain(base):
        return True
    return any(host == d.lower() or host.endswith("." + d.lower()) for d in (allowed_domains or []))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _private_addr(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0].strip("[]"))
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
            or ip.is_unspecified)


def private_allowed(explicit: bool = False) -> bool:
    return explicit or os.environ.get("HUNT_ALLOW_PRIVATE_URLS") == "1"


def check_url(url: str, allow_private: bool = False, allow_boards: bool = False) -> str:
    """Raise UnsafeURL unless `url` is a fetchable public http(s) URL. Returns the URL.

    Job-board hosts are refused for anything the pipeline fetches on its own (crawls, configured pages); only a link the
    user hands over explicitly may pass `allow_boards=True`."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURL(f"only http(s) URLs are allowed (got '{parsed.scheme or 'none'}:')")
    host = host_of(url)
    if not host:
        raise UnsafeURL("URL has no host")
    if is_blocked_host(host) and not allow_boards:
        raise UnsafeURL(f"{host} is not scraped. {IMPORT_HINT}")
    if not private_allowed(allow_private):
        try:
            addrs = [host] if _is_ip(host) else [ai[4][0] for ai in socket.getaddrinfo(host, None)]
        except socket.gaierror as e:
            raise UnsafeURL(f"cannot resolve {host}: {e}") from e
        if any(_private_addr(a) for a in addrs):
            raise UnsafeURL(f"{host} resolves to a private/loopback address (SSRF protection; "
                            "set allow_private for local testing)")
    return url


class Robots:
    """robots.txt cache (one fetch per host). 4xx → everything allowed; 5xx/unreachable → treated as disallowed."""

    def __init__(self, user_agent: str, fetch=None):
        self.agent = user_agent
        self._fetch = fetch or self._http_fetch
        self._parsers: dict[str, RobotFileParser | None] = {}

    def _http_fetch(self, url: str) -> tuple[int, str]:
        req = urllib.request.Request(url, headers={"User-Agent": self.agent})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, resp.read(500_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, ""
        except Exception:
            return 599, ""

    def allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._parsers:
            status, text = self._fetch(f"{origin}/robots.txt")
            if 200 <= status < 300:
                rp = RobotFileParser()
                rp.parse(text.splitlines())
                self._parsers[origin] = rp
            elif status >= 500:
                rp = RobotFileParser()
                rp.disallow_all = True
                self._parsers[origin] = rp
            else:
                self._parsers[origin] = None
        rp = self._parsers[origin]
        return True if rp is None else rp.can_fetch(self.agent, url)
