"""1-Click Browser Clipper Bookmarklet — sends any open job posting directly to localhost.

Works on LinkedIn, Indeed, Glassdoor, StepStone, Xing, Greenhouse, Lever, Ashby, and any
company career page because it runs inside the user's own browser tab on the page they are
already reading (zero automated scraping, zero login bypass, zero bot detection).
Uses a hidden form POST to `http://127.0.0.1:<port>/clip` with a persistent per-install
`clip_token` so HTTPS pages bypass `connect-src` CSP and CORS cleanly.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urlparse

from src import db, paste


def build_bookmarklet(origin: str, clip_token: str) -> str:
    """Return a compact, self-contained `javascript:` bookmarklet URI.

    Passes extracted posting data via URL fragment (`#htj=...`) to `GET <origin>/clip`, which
    then POSTs same-origin to `POST /clip`. This works on strict-CSP / COOP sites like LinkedIn,
    StepStone, Xing, Glassdoor, and Indeed without triggering `form-action`, `connect-src`, CORS,
    or HTTPS→HTTP mixed-content blocks.
    """
    origin_js = json.dumps(origin.rstrip("/"))
    tok_js = json.dumps(clip_token)
    script = (
        "(function(){"
        "function txt(s){return (s||'').replace(/\\s+/g,' ').trim();}"
        "function q(sel){var e=document.querySelector(sel);return e?txt(e.innerText||e.textContent):'';}"
        "var title='',company='',loc='',desc='';"
        "try{"
        "var scripts=document.querySelectorAll('script[type=\"application/ld+json\"]');"
        "for(var i=0;i<scripts.length;i++){"
        "var raw=JSON.parse(scripts[i].textContent||'{}');"
        "var arr=Array.isArray(raw)?raw:(raw['@graph']||[raw]);"
        "for(var j=0;j<arr.length;j++){"
        "var n=arr[j];"
        "if(n&&String(n['@type']||'').toLowerCase().indexOf('jobposting')!==-1){"
        "title=title||txt(n.title);"
        "if(n.hiringOrganization){company=company||txt(n.hiringOrganization.name||n.hiringOrganization);}"
        "if(n.jobLocation){var jl=Array.isArray(n.jobLocation)?n.jobLocation[0]:n.jobLocation;"
        "var ad=jl&&jl.address;if(ad){loc=loc||txt([ad.addressLocality,ad.addressRegion,ad.addressCountry].filter(Boolean).join(', '));}}"
        "if(n.description){var d=document.createElement('div');d.innerHTML=n.description;desc=desc||(d.innerText||'').trim();}"
        "}}}"
        "}catch(e){}"
        "if(!title){title=q('h1')||q('.job-details-jobs-unified-top-card__job-title')||txt(document.title.split('|')[0].split(' - ')[0]);}"
        "if(!company){"
        "var og=document.querySelector('meta[property=\"og:site_name\"],meta[name=\"application-name\"]');"
        "company=q('.job-details-jobs-unified-top-card__company-name')||q('[data-company-name]')||q('[data-at=\"metadata-company-name\"]')||q('[itemprop=\"hiringOrganization\"]')||q('.employerName')||(og&&txt(og.getAttribute('content')))||'';"
        "}"
        "if(!loc){loc=q('.job-details-jobs-unified-top-card__primary-description-container')||q('[data-at=\"metadata-location\"]')||q('[data-testid=\"inlineHeader-companyLocation\"]')||'';}"
        "var selText=(window.getSelection&&window.getSelection().toString()||'').trim();"
        "if(selText.length>80){desc=selText;}"
        "if(!desc||desc.length<80){"
        "var c=document.querySelector('.jobs-description__content,.jobs-description,#jobDescriptionText,[data-at=\"job-ad-content\"],.jobDescriptionContent,main,article')||document.body;"
        "desc=(c&&c.innerText||'').trim();"
        "}"
        "var payload={clip_token:" + tok_js + ",title:title.slice(0,260),company:company.slice(0,200),location:loc.slice(0,200),url:location.href.slice(0,2000),text:desc.slice(0,12000)};"
        f"window.open({origin_js}+'/clip#htj='+encodeURIComponent(JSON.stringify(payload)),'_blank');"
        "})();"
    )
    return "javascript:" + script


CLIP_RECEIVER_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Importing Job — Hunt the Job</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #f7f8fa; color: #101828; display: grid; place-items: center; min-height: 100vh; margin: 0; }
    .box { background: #fff; border: 1px solid #e4e7ec; border-radius: 12px; padding: 28px 32px; max-width: 480px; width: 90%; box-shadow: 0 4px 16px rgba(16,24,40,.08); }
    h2 { margin: 0 0 8px; font-size: 18px; }
    p { margin: 0 0 14px; color: #475467; font-size: 14px; line-height: 1.5; }
    .err { color: #b91c1c; background: #fee2e2; padding: 10px 12px; border-radius: 8px; font-size: 13px; display: none; margin-bottom: 12px; }
    a.btn { display: inline-block; padding: 8px 14px; background: #4f46e5; color: #fff; border-radius: 7px; text-decoration: none; font-size: 13px; font-weight: 500; }
  </style>
</head>
<body>
  <div class="box">
    <h2 id="stTitle">Importing job into Hunt the Job…</h2>
    <p id="stMsg">Saving the clipped job posting locally and opening it in Saved Jobs.</p>
    <div class="err" id="stErr"></div>
    <a class="btn" href="/">Open Hunt the Job</a>
  </div>
  <script>
    (async function () {
      const errEl = document.getElementById("stErr");
      const titleEl = document.getElementById("stTitle");
      const msgEl = document.getElementById("stMsg");
      function fail(msg) {
        titleEl.textContent = "Could not import job";
        msgEl.textContent = "Tip: highlight the job description text on the page before clicking the bookmarklet, or paste it using + Add Job.";
        errEl.textContent = msg;
        errEl.style.display = "block";
      }
      const hash = window.location.hash || "";
      if (!hash.startsWith("#htj=")) {
        return fail("No clipped job data was received. Click the 'Send to Hunt the Job' bookmarklet while viewing a job posting.");
      }
      let payload;
      try {
        payload = JSON.parse(decodeURIComponent(hash.slice(5)));
      } catch (e) {
        return fail("Could not decode clipped job data: " + e.message);
      }
      // Clear fragment immediately from browser history/address bar
      history.replaceState({}, "", "/clip");
      try {
        const resp = await fetch("/clip", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          return fail(data.error || ("HTTP " + resp.status));
        }
        titleEl.textContent = "Job saved!";
        msgEl.textContent = "Opening " + (data.title || "your job") + " in Hunt the Job…";
        window.location.replace("/?job=" + encodeURIComponent(data.id));
      } catch (e) {
        fail("Failed to contact local server: " + e.message);
      }
    })();
  </script>
</body>
</html>
"""


def _clean_field(val: str | None, limit: int) -> str:
    return re.sub(r"\s+", " ", (val or "")).strip()[:limit]


def _host_source(url: str) -> str:
    try:
        host = urlparse(url).hostname or ""
        host = host.lower().removeprefix("www.")
        for name in ("linkedin", "indeed", "glassdoor", "stepstone", "xing", "greenhouse", "lever", "ashby"):
            if name in host:
                return f"clipper:{name}"
        return f"clipper:{host[:40]}" if host else "clipper"
    except Exception:
        return "clipper"


_DNS_HOST_RE = re.compile(r"^(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/.*)?$", re.I)
_NOISE_SUBDOMAINS = {"www", "jobs", "job", "careers", "career", "karriere", "apply", "boards", "work", "join", "talent", "recruiting", "hire", "hiring", "app", "my", "portal", "de", "en", "us", "eu", "uk"}
_GENERIC_ATS_HOSTS = {"greenhouse", "lever", "ashbyhq", "myworkdayjobs", "workday", "personio", "recruitee", "smartrecruiters", "linkedin", "indeed", "glassdoor", "bamboohr", "teamtailor", "icims", "taleo", "successfactors", "stepstone", "xing"}


def _company_from_hostname(host_or_url: str) -> str:
    """Turn a company career host like `careers.ey.com` into a readable brand (`EY`), ignoring ATS hosts."""
    raw = (host_or_url or "").strip().lower()
    if "://" in raw:
        raw = urlparse(raw).hostname or ""
    raw = raw.split("/")[0].split(":")[0]
    parts = [p for p in raw.split(".") if p]
    if len(parts) < 2:
        return ""
    # Drop country/generic TLD suffixes (e.g. .com, .de, .co.uk)
    core = parts[:-2] if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac", "gov") else parts[:-1]
    meaningful = [p for p in core if p not in _NOISE_SUBDOMAINS]
    if not meaningful:
        return ""
    brand = meaningful[-1]
    if brand in _GENERIC_ATS_HOSTS:
        return ""
    if len(brand) <= 3 and brand.isalpha():
        return brand.upper()
    return brand.replace("-", " ").title()


def _resolve_clipped_company(raw_company: str, clean_text: str, clean_url: str | None) -> str:
    """Resolve the real hiring company from clipped fields, avoiding raw DNS hostnames like `careers.ey.com`."""
    cand = (raw_company or "").strip()
    is_dns = bool(cand and _DNS_HOST_RE.fullmatch(cand))
    if cand and not is_dns and cand.lower() not in _GENERIC_ATS_HOSTS and cand.lower() not in _NOISE_SUBDOMAINS:
        return cand

    # 1. Try verbatim heuristic extraction from the clipped job description
    meta = paste.heuristic_metadata(clean_text)
    if meta.get("company"):
        return meta["company"]

    # 2. If a cloud LLM or already-running local server is ready, ask it for verbatim company name
    try:
        from src import llm

        llm_cfg = llm.core.load_prefs().get("llm") or {}
        prov = llm.configured_provider("evaluation", llm_cfg)
        if prov in llm.CLOUD_PROVIDERS or llm.check_local(("evaluation",)):
            extracted = paste.extract_metadata(clean_text, chat_json=llm.chat_json)
            if extracted.get("company"):
                return extracted["company"]
    except Exception:
        pass

    # 3. Clean fallback from the hostname (e.g. careers.ey.com -> EY)
    brand = _company_from_hostname(cand if is_dns else (clean_url or ""))
    return brand or "Unknown Company"


def ingest_clipped_job(
    *,
    title: str = "",
    company: str = "",
    location: str = "",
    url: str = "",
    text: str = "",
    triage_state: str = "saved",
) -> dict:
    """Validate and save a job clipped from the user's browser."""
    clean_url = _clean_field(url, 2000) or None
    clean_title = _clean_field(title, 260)
    clean_company = _clean_field(company, 200)
    clean_loc = _clean_field(location, 200)
    clean_text = (text or "").replace("\r\n", "\n").strip()[:28000]

    if len(clean_text) < 40:
        raise ValueError("Clipped page contained too little job description text. Try highlighting the description before clicking the bookmarklet.")

    meta = paste.heuristic_metadata(clean_text)
    final_title = clean_title or meta.get("title") or "Clipped Role"
    final_company = _resolve_clipped_company(clean_company, clean_text, clean_url)
    final_loc = clean_loc or meta.get("location") or None
    source = _host_source(clean_url or "")

    existing_id = db.job_id_for_url(clean_url) if clean_url else None
    if existing_id:
        if triage_state == "saved":
            db.approve_job(existing_id)
        row = db.get_job(existing_id)
        return {"id": existing_id, "new": False, "title": row["title"], "company": row["company"], "source": source}

    header = [
        f"Title: {final_title}",
        f"Company: {final_company}",
        f"Location: {final_loc or 'Unknown'}",
        f"Source URL: {clean_url or 'n/a'}",
        "",
    ]
    raw_text = "\n".join(header) + clean_text
    job_id = db.insert_job(
        title=final_title,
        company=final_company,
        raw_text=raw_text,
        url=clean_url,
        location=final_loc,
        source=source,
        triage_state=triage_state,
    )
    return {"id": job_id, "new": True, "title": final_title, "company": final_company, "source": source}
