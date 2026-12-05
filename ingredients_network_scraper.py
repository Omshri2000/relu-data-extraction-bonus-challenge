import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse
import pandas as pd
from playwright.sync_api import sync_playwright

BASE_URL = "https://www.ingredientsnetwork.com/"
RAW_JSON = Path("ingredients_network_raw.json")
CLEAN_CSV = Path("ingredients_network_results.csv")

COLUMNS = [
    "Company Name",
    "Company Description",
    "Sales Markets",
    "Primary Business Activity",
    "Categories",
    "Events",
    "Address",
    "Email",
    "Telephone",
    "Website",
]

INDEX_PAGE_RE = re.compile(r"/company/(?:[a-z]{1,2}|0-9)\.html$", re.I)


def clean_text(val: str) -> str:
    if not val:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def is_company_profile_url(url: str) -> bool:
    parsed = urlparse(url)
    if "ingredientsnetwork.com" not in parsed.netloc.lower():
        return False
    path = parsed.path.lower()
    if INDEX_PAGE_RE.search(path):
        return False
    if "/company/" in path and path.endswith(".html"):
        return True
    if "-comp" in path or "/supplier/" in path:
        return True
    return False


def dismiss_banners(page) -> None:
    for pat in (r"\baccept all\b", r"\baccept\b", r"\bagree\b", r"\bgot it\b", r"\bclose\b"):
        loc = page.get_by_role("button", name=re.compile(pat, re.I))
        if loc.count() > 0:
            try:
                if loc.first.is_visible():
                    loc.first.click(timeout=1500)
                    page.wait_for_timeout(400)
            except Exception:
                pass


def extract_profile_record(page, profile_url: str) -> dict | None:
    payload = page.evaluate(
        """() => {
            const title = document.title || '';
            const h1 = document.querySelector('h1');
            const companyName = h1 ? (h1.innerText || '').trim() : '';

            const kv = {};
            const addKv = (k, v) => {
                const key = (k || '').replace(/[:\\s]+$/g, '').trim().toLowerCase();
                const val = (v || '').replace(/\\s+/g, ' ').trim();
                if (key && val && !kv[key]) kv[key] = val;
            };

            document.querySelectorAll('dt').forEach(dt => {
                const dd = dt.nextElementSibling;
                if (dd && dd.tagName.toLowerCase() === 'dd') addKv(dt.innerText, dd.innerText);
            });

            document.querySelectorAll('tr').forEach(tr => {
                const cells = tr.querySelectorAll('th, td');
                if (cells.length >= 2) addKv(cells[0].innerText, cells[1].innerText);
            });

            document.querySelectorAll('h2, h3, h4, strong, b, label, .label, .field-label').forEach(el => {
                const labelTxt = (el.innerText || '').trim();
                if (labelTxt.length > 1 && labelTxt.length < 45) {
                    const next = el.nextElementSibling;
                    if (next && next.innerText) {
                        addKv(labelTxt, next.innerText);
                    } else if (el.parentElement) {
                        const parentTxt = (el.parentElement.innerText || '').trim();
                        if (parentTxt.length > labelTxt.length + 2) {
                            addKv(labelTxt, parentTxt.slice(labelTxt.length));
                        }
                    }
                }
            });

            const metaDesc = document.querySelector('meta[name="description"]');
            const metaContent = metaDesc ? (metaDesc.getAttribute('content') || '').trim() : '';

            const mailLinks = Array.from(document.querySelectorAll('a[href^="mailto:"]'))
                .map(a => a.href.replace(/^mailto:/i, '').split('?')[0].trim())
                .filter(Boolean);

            const telLinks = Array.from(document.querySelectorAll('a[href^="tel:"]'))
                .map(a => a.href.replace(/^tel:/i, '').trim())
                .filter(Boolean);

            const extLinks = Array.from(document.querySelectorAll('a[href^="http"]'))
                .map(a => a.href.trim())
                .filter(h => {
                    const low = h.toLowerCase();
                    return !low.includes('ingredientsnetwork.com') &&
                           !low.includes('informa') &&
                           !low.includes('facebook.com') &&
                           !low.includes('linkedin.com') &&
                           !low.includes('twitter.com') &&
                           !low.includes('x.com') &&
                           !low.includes('youtube.com') &&
                           !low.includes('instagram.com') &&
                           !low.includes('google.com');
                });

            const bodyText = document.body ? (document.body.innerText || '') : '';
            return { title, companyName, kv, metaContent, mailLinks, telLinks, extLinks, bodyText };
        }"""
    )

    company_name = clean_text(payload.get("companyName", ""))
    if not company_name or company_name.lower().startswith("ingredient suppliers"):
        return None

    kv = payload.get("kv", {})
    body_text = clean_text(payload.get("bodyText", ""))

    def pick(keys, default="Unspecified"):
        for k in keys:
            k_low = k.lower()
            if k_low in kv and clean_text(kv[k_low]):
                return clean_text(kv[k_low])
            for found_k, found_v in kv.items():
                if k_low in found_k and clean_text(found_v):
                    return clean_text(found_v)
        return default

    description = pick(
        ["company description", "about us", "about", "overview", "profile", "description"],
        default=clean_text(payload.get("metaContent", "")) or body_text[:350] or "Unspecified",
    )
    sales_markets = pick(["sales markets", "sales market", "markets", "export markets", "regions"])
    primary_activity = pick(["primary business activity", "business activity", "company type", "supplier type", "activity"])
    categories = pick(["categories", "product categories", "ingredients", "products", "sectors"])
    events = pick(["events", "exhibitions", "trade shows", "shows", "attending"])
    address = pick(["address", "headquarters", "location", "country", "office"])

    mails = payload.get("mailLinks", [])
    if mails:
        email = clean_text(mails[0])
    else:
        m_email = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", body_text)
        email = clean_text(m_email.group(0)) if m_email else pick(["email", "e-mail"], default="Not Provided")

    tels = payload.get("telLinks", [])
    if tels:
        telephone = clean_text(tels[0])
    else:
        tel_kv = pick(["telephone", "phone", "tel", "contact number"], default="")
        if tel_kv:
            telephone = tel_kv
        else:
            m_tel = re.search(r"(?:\+\d{1,3}[\s.-]?)?\(?\d{2,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,4}", body_text)
            telephone = clean_text(m_tel.group(0)) if m_tel else "Not Provided"

    exts = payload.get("extLinks", [])
    website = clean_text(exts[0]) if exts else pick(["website", "web", "url"], default=profile_url)

    return {
        "Company Name": company_name,
        "Company Description": description,
        "Sales Markets": sales_markets,
        "Primary Business Activity": primary_activity,
        "Categories": categories,
        "Events": events,
        "Address": address,
        "Email": email,
        "Telephone": telephone,
        "Website": website,
        "_source_url": profile_url,
    }


def main(max_index_pages: int = 10, max_profiles: int = 35) -> None:
    visited = set()
    index_queue = [
        BASE_URL,
        "https://www.ingredientsnetwork.com/company/a.html",
        "https://www.ingredientsnetwork.com/company/b.html",
        "https://www.ingredientsnetwork.com/company/c.html",
        "https://www.ingredientsnetwork.com/company/p.html",
        "https://www.ingredientsnetwork.com/company/s.html",
    ]
    profile_queue = []
    records = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', { get: () => undefined });")
        page = context.new_page()

        index_visits = 0
        while index_queue and index_visits < max_index_pages and len(profile_queue) < max_profiles * 2:
            url = index_queue.pop(0)
            if url in visited:
                continue
            visited.add(url)
            index_visits += 1
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=40000)
                page.wait_for_timeout(1500)
                dismiss_banners(page)
                hrefs = page.evaluate(
                    "() => Array.from(document.querySelectorAll('a[href]')).map(a => a.getAttribute('href') || '')"
                )
                for h in hrefs:
                    full_u = urljoin(url, h).split("#")[0]
                    if is_company_profile_url(full_u) and full_u not in visited and full_u not in profile_queue:
                        profile_queue.append(full_u)
                print(f"[Index {index_visits}/{max_index_pages}] {url} -> Discovered {len(profile_queue)} profile links")
            except Exception as exc:
                print(f"Index error {url}: {exc}")

        for idx, prof_url in enumerate(profile_queue[:max_profiles], start=1):
            if prof_url in visited:
                continue
            visited.add(prof_url)
            try:
                page.goto(prof_url, wait_until="domcontentloaded", timeout=40000)
                page.wait_for_timeout(1500)
                dismiss_banners(page)
                rec = extract_profile_record(page, prof_url)
                if rec:
                    records.append(rec)
                    print(f"[Profile {idx}/{min(len(profile_queue), max_profiles)}] Extracted: {rec['Company Name']}")
            except Exception as exc:
                print(f"Profile error {prof_url}: {exc}")

        browser.close()

    RAW_JSON.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved raw JSON ({len(records)} profiles) to {RAW_JSON}")

    if records:
        df = pd.DataFrame(records)
        for col in COLUMNS:
            if col not in df.columns:
                df[col] = "Unspecified"
            df[col] = df[col].apply(lambda v: clean_text(v) if clean_text(v) else "Unspecified")
        df = df.drop_duplicates(subset=["Company Name"]).reset_index(drop=True)
        df[COLUMNS].to_csv(CLEAN_CSV, index=False, encoding="utf-8")
        print(f"Saved {len(df)} clean company rows to {CLEAN_CSV}")
    else:
        print("No individual profile pages extracted; keeping existing CSV intact.")


if __name__ == "__main__":
    main(max_index_pages=10, max_profiles=35)