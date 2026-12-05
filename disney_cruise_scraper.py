import json
import re
from pathlib import Path
import pandas as pd
from playwright.sync_api import sync_playwright

URL = "https://disneycruise.disney.go.com/en-in/"
RAW_JSON = Path("disney_cruise_raw.json")
CLEAN_CSV = Path("disney_cruise_results.csv")


def normalize_space(value: str) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def agree_and_dismiss_modals(page) -> None:
    """Step 1: Handle consent, cookie, or region modals."""
    patterns = [
        r"\bagree\b",
        r"\baccept all\b",
        r"\baccept\b",
        r"\bcontinue\b",
        r"\bgot it\b",
        r"\bclose\b",
    ]
    for pat in patterns:
        locator = page.get_by_role("button", name=re.compile(pat, re.I))
        if locator.count() > 0 and locator.first.is_visible():
            try:
                locator.first.click(timeout=2500)
                page.wait_for_timeout(800)
            except Exception:
                pass


def click_view_dates(page) -> None:
    """Step 2: Programmatically click View Dates without blocking on SPA navigation."""
    view_dates = page.get_by_role("link", name=re.compile(r"view dates", re.I)).or_(
        page.get_by_role("button", name=re.compile(r"view dates", re.I))
    )
    if view_dates.count() > 0:
        try:
            view_dates.first.scroll_into_view_if_needed(timeout=3000)
            view_dates.first.click(no_wait_after=True, timeout=5000)
        except Exception as exc:
            print(f"View Dates click note: {exc}")

    for _ in range(20):
        try:
            txt = (page.inner_text("body") or "").strip()
            if len(txt) > 1500 and (
                "nights" in txt.lower() or "sailing to" in txt.lower() or "price from" in txt.lower()
            ):
                break
        except Exception:
            pass
        page.wait_for_timeout(1000)


def parse_api_product(prod: dict) -> dict:
    title = normalize_space(
        prod.get("productDisplayName") or prod.get("productName") or prod.get("title") or prod.get("productId") or ""
    )

    ship = ""
    duration = ""
    price = ""
    booking_url = ""
    destinations = []
    departure_port = ""
    sail_dates = []
    holiday_flag = False

    def walk(obj, key_hint=""):
        nonlocal ship, duration, price, booking_url, departure_port, holiday_flag
        if isinstance(obj, dict):
            # Prefer explicit convertedTotal/convertedCurrency or total/currency when present
            if not price and "convertedTotal" in obj and obj["convertedTotal"] is not None:
                curr = normalize_space(str(obj.get("convertedCurrency") or "INR"))
                amt = normalize_space(str(obj.get("convertedTotal")))
                if amt:
                    price = f"{curr} {amt}".strip()
            elif not price and "total" in obj and obj["total"] is not None and any(
                k in obj for k in ("currency", "subtotal", "tax", "convertedTotal")
            ):
                curr = normalize_space(str(obj.get("currency") or "USD"))
                amt = normalize_space(str(obj.get("total")))
                if amt:
                    price = f"{curr} {amt}".strip()

            for k, v in obj.items():
                kl = str(k).lower()
                if not ship and any(w in kl for w in ("shipname", "vesselname", "ship")):
                    if isinstance(v, str) and 2 < len(v.strip()) < 60:
                        ship = normalize_space(v)
                    elif isinstance(v, dict):
                        nm = normalize_space(v.get("name") or v.get("displayName") or "")
                        if nm:
                            ship = nm
                if not duration and any(w in kl for w in ("duration", "nights", "numberofnights")):
                    if isinstance(v, (str, int, float)) and normalize_space(str(v)):
                        duration = normalize_space(str(v))
                if not price and any(w in kl for w in ("price", "fare", "startingfrom", "amount")):
                    if isinstance(v, (str, int, float)) and normalize_space(str(v)):
                        s_p = normalize_space(str(v))
                        if len(s_p) < 40:
                            price = s_p
                if not booking_url and any(w in kl for w in ("url", "link", "bookingurl", "detailurl")):
                    if isinstance(v, str) and v.startswith(("http", "/")):
                        booking_url = (
                            f"https://disneycruise.disney.go.com{v}" if v.startswith("/") else v
                        )
                if kl in {"departureport", "embarkationport", "homeport", "originport", "portfrom"} and isinstance(v, (str, dict)):
                    val = v.get("name") or v.get("displayName") or v.get("label") or "" if isinstance(v, dict) else v
                    if val and not departure_port:
                        departure_port = normalize_space(val)
                if any(w in kl for w in ("destination", "region", "portofcall", "ports", "itinerary")):
                    if isinstance(v, str) and normalize_space(v):
                        destinations.append(normalize_space(v))
                    elif isinstance(v, dict):
                        nm = normalize_space(v.get("name") or v.get("displayName") or v.get("label") or "")
                        if nm:
                            destinations.append(nm)
                if any(w in kl for w in ("sailingdate", "saildate", "startdate", "departuredate", "dates")):
                    if isinstance(v, str) and normalize_space(v):
                        sail_dates.append(normalize_space(v))
                if any(w in kl for w in ("holiday", "specialoffer", "theme", "offer")):
                    s_val = str(v).lower()
                    if any(h in s_val for h in ("holiday", "christmas", "new year", "halloween", "merrytime", "thanksgiving")):
                        holiday_flag = True
                walk(v, kl)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, (str, int, float)):
                    s_item = normalize_space(str(item))
                    if s_item and any(w in key_hint for w in ("destination", "region", "port", "itinerary")):
                        destinations.append(s_item)
                    elif s_item and any(w in key_hint for w in ("date", "sailing")):
                        sail_dates.append(s_item)
                else:
                    walk(item, key_hint)

    walk(prod)

    raw_blob = normalize_space(json.dumps(prod, ensure_ascii=False))
    if not duration:
        m_dur = re.search(r"\b(\d+-Night)\b", title, re.I)
        if m_dur:
            duration = m_dur.group(1)

    if not departure_port:
        m_from = re.search(r"\bfrom\s+([A-Z][A-Za-z\s,.-]+?)(?:\s+with\b|\s+to\b|$)", title)
        if m_from:
            departure_port = normalize_space(m_from.group(1))
    if not departure_port:
        departure_port = "Not Specified"

    if not ship:
        m_ship = re.search(r"\b(Disney\s+(?:Magic|Wonder|Dream|Fantasy|Wish|Treasure|Destiny|Adventure|Believe))\b", raw_blob, re.I)
        if m_ship:
            ship = normalize_space(m_ship.group(1))

    if not price:
        m_conv = re.search(r'"convertedTotal"\s*:\s*([0-9]+(?:\.[0-9]+)?)', raw_blob)
        m_curr = re.search(r'"convertedCurrency"\s*:\s*"([A-Z]+)"', raw_blob)
        if m_conv and m_curr:
            price = f"{m_curr.group(1)} {m_conv.group(1)}"
        else:
            m_tot = re.search(r'"total"\s*:\s*([0-9]+(?:\.[0-9]+)?)', raw_blob)
            m_cur = re.search(r'"currency"\s*:\s*"([A-Z]+)"', raw_blob)
            if m_tot and m_cur:
                price = f"{m_cur.group(1)} {m_tot.group(1)}"
            else:
                m_price = re.search(r"(?:₹|\$|INR|USD)\s*[\d,]+(?:\.\d{2})?", raw_blob)
                if m_price:
                    price = normalize_space(m_price.group(0))
    if not price:
        price = "See booking page"

    dest_str = " - ".join(dict.fromkeys([d for d in destinations if len(d) < 80]))
    if not dest_str:
        m_dest = re.search(
            r"\b(Pacific|Caribbean|Bahamas|Alaska|Europe|Mediterranean|Transatlantic|Hawaii|Bermuda|Canada|Mexico)\b",
            f"{title} {raw_blob}",
            re.I,
        )
        if m_dest:
            dest_str = m_dest.group(1)

    location = dest_str or departure_port
    unique_dates = list(dict.fromkeys(sail_dates))
    num_dates = len(unique_dates)
    if num_dates == 0:
        m_cnt = re.search(r"\bShow\s+(\d+)\s+Dates?\b", raw_blob, re.I)
        if m_cnt:
            num_dates = int(m_cnt.group(1))

    if not holiday_flag and re.search(
        r"\b(holiday|christmas|new year|halloween|thanksgiving|very merrytime|halloween on the high seas)\b",
        f"{title} {raw_blob}",
        re.I,
    ):
        holiday_flag = True

    return {
        "Title": title,
        "Ship": ship or "Disney Cruise Line",
        "Departure Port": departure_port,
        "Duration": duration,
        "Destination / Itinerary": dest_str,
        "Location": location,
        "Dates": " | ".join(unique_dates) if unique_dates else "See sailing calendar",
        "Num Dates": num_dates,
        "Is Holiday": holiday_flag,
        "Price": price,
        "Booking URL": booking_url or URL,
        "Raw Content": raw_blob,
        "_product_id": normalize_space(str(prod.get("productId") or "")),
    }


def extract_dom_cards(page) -> list[dict]:
    """Extract rendered cruise card blocks and links from Frame 0."""
    return page.evaluate(
        """() => {
            const blocks = Array.from(document.querySelectorAll('div, li, article, section'))
                .filter(el => {
                    const t = (el.innerText || '').trim();
                    const hasPriceOrDates = /Price from|Show \\d+ Dates|Sailing to/i.test(t);
                    const hasCruiseTitle = /\\d+-Night\\s+.+Cruise/i.test(t);
                    return hasPriceOrDates && hasCruiseTitle && t.length > 80 && t.length < 2200;
                });

            const leafBlocks = blocks.filter(el => !blocks.some(other => other !== el && el.contains(other)));
            return leafBlocks.map((el, idx) => {
                const links = Array.from(el.querySelectorAll('a[href]')).map(a => a.href);
                return {
                    index: idx,
                    raw_text: (el.innerText || '').trim(),
                    url: links[0] || ''
                };
            });
        }"""
    )


def parse_dom_card(item: dict) -> dict:
    raw_text = item.get("raw_text", "")
    lines = [normalize_space(line) for line in raw_text.splitlines() if normalize_space(line)]

    title = ""
    for line in lines:
        if re.search(r"\b\d+-Night\b.*\bCruise\b", line, re.I):
            title = line
            break
    if not title and lines:
        title = lines[0]

    duration = ""
    m_dur = re.search(r"\b(\d+-Night)\b", title, re.I)
    if m_dur:
        duration = m_dur.group(1)

    departure_port = ""
    m_from = re.search(r"\bCruise\s+from\s+(.+)$", title, re.I)
    if m_from:
        departure_port = normalize_space(m_from.group(1))
    if not departure_port:
        departure_port = "Not Specified"

    destination = ""
    for i, line in enumerate(lines):
        if re.fullmatch(r"Sailing to", line, re.I) and i + 1 < len(lines):
            destination = lines[i + 1]
            break
    if not destination:
        m_dest = re.search(
            r"\b(Pacific|Caribbean|Bahamas|Alaska|Europe|Mediterranean|Transatlantic|Hawaii|Bermuda|Canada|Mexico)\b",
            raw_text,
            re.I,
        )
        if m_dest:
            destination = m_dest.group(1)

    m_ship = re.search(r"\b(Disney\s+(?:Magic|Wonder|Dream|Fantasy|Wish|Treasure|Destiny|Adventure|Believe))\b", raw_text, re.I)
    ship = normalize_space(m_ship.group(1)) if m_ship else "Disney Cruise Line"

    m_price = re.search(r"(?:₹|\$|INR|USD)\s*[\d,]+(?:\.\d{2})?", raw_text)
    price = normalize_space(m_price.group(0)) if m_price else "See booking page"

    num_dates = 0
    m_dates = re.search(r"\bShow\s+(\d+)\s+Dates?\b", raw_text, re.I)
    if m_dates:
        num_dates = int(m_dates.group(1))

    is_holiday = bool(
        re.search(
            r"\b(holiday|christmas|new year|halloween|thanksgiving|very merrytime|halloween on the high seas)\b",
            raw_text,
            re.I,
        )
    )

    location = destination or departure_port

    return {
        "Title": title,
        "Ship": ship,
        "Departure Port": departure_port,
        "Duration": duration,
        "Destination / Itinerary": destination,
        "Location": location,
        "Dates": m_dates.group(0) if m_dates else "See sailing calendar",
        "Num Dates": num_dates,
        "Is Holiday": is_holiday,
        "Price": price,
        "Booking URL": normalize_space(item.get("url", "")) or URL,
        "Raw Content": normalize_space(raw_text),
        "_product_id": "",
    }


def main(min_steps: int = 35) -> None:
    api_products = []
    dom_records = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        def handle_response(resp):
            if "available-products" in resp.url and resp.status == 200:
                try:
                    data = resp.json()
                    prods = data.get("products") if isinstance(data, dict) else None
                    if isinstance(prods, list):
                        api_products.extend(prods)
                        print(f"Intercepted available-products: +{len(prods)} products (totalPages={data.get('totalPages')})")
                except Exception:
                    pass

        page.on("response", handle_response)

        # Step 1 & 2: Navigate, agree, and click View Dates
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
        agree_and_dismiss_modals(page)
        click_view_dates(page)

        print("Current URL:", page.url)

        # Step 3 & 4: Scroll and paginate through at least 35 steps/pages
        for step in range(1, min_steps + 1):
            page.evaluate("window.scrollBy(0, 900)")
            page.wait_for_timeout(1200)

            cards = extract_dom_cards(page)
            dom_records.extend(cards)

            paginated = False
            for sel in [
                'button[aria-label*="next" i]',
                'a[aria-label*="next" i]',
                'button:has-text("Next")',
                'a:has-text("Next")',
                'button:has-text("Load More")',
                'button:has-text("Show More")',
            ]:
                loc = page.locator(sel)
                if loc.count() > 0:
                    try:
                        if loc.first.is_visible() and loc.first.is_enabled():
                            loc.first.scroll_into_view_if_needed(timeout=2000)
                            loc.first.click(timeout=2500)
                            page.wait_for_timeout(1800)
                            paginated = True
                            break
                    except Exception:
                        pass

            if not paginated and step % 3 == 0:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1200)

            if step % 5 == 0 or step == 1:
                print(
                    f"Step {step}/{min_steps}: DOM cards={len(cards)} (cum DOM={len(dom_records)}), API products={len(api_products)}"
                )

        browser.close()

    # Step 5: Save temporary/raw JSON before cleaning
    RAW_JSON.write_text(
        json.dumps({"api_products": api_products, "dom_cards": dom_records}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Saved raw snapshot to {RAW_JSON}")

    parsed_rows = [parse_api_product(item) for item in api_products] + [parse_dom_card(item) for item in dom_records]
    df = pd.DataFrame(parsed_rows)

    if df.empty:
        print("No cruise records captured.")
        return

    for col in ["Title", "Location", "Raw Content"]:
        df = df[df[col].notna() & (df[col].astype(str).str.strip() != "")]

    df["_dedup_key"] = df.apply(
        lambda r: r["_product_id"] if r["_product_id"] else f"{r['Title']}|{r['Location']}|{r['Dates']}",
        axis=1,
    )
    df = df.drop_duplicates(subset=["_dedup_key"]).drop(columns=["_dedup_key", "_product_id"]).reset_index(drop=True)

    # Step 6: Store cleansed data in CSV
    df.to_csv(CLEAN_CSV, index=False, encoding="utf-8")
    print(f"Saved {len(df)} cleaned cruise rows to {CLEAN_CSV}")

    pacific_count = int(
        (
            df["Destination / Itinerary"].astype(str).str.contains("pacific", case=False, na=False)
            | df["Title"].astype(str).str.contains("pacific", case=False, na=False)
        ).sum()
    )
    total_cruises = int(len(df))
    holiday_count = int(df["Is Holiday"].sum())
    more_than_2_dates = int((pd.to_numeric(df["Num Dates"], errors="coerce").fillna(0) > 2).sum())
    miami_london_count = int(
        (
            df["Departure Port"].astype(str).str.contains(r"\b(?:miami|london)\b", case=False, regex=True, na=False)
            | df["Title"].astype(str).str.contains(r"\b(?:miami|london)\b", case=False, regex=True, na=False)
        ).sum()
    )

    print("\n=== Disney Cruise Answers ===")
    print(f"(i) Pacific destination cruises: {pacific_count}")
    print(f"(ii) Total cruises: {total_cruises}")
    print(f"(iii) Holiday cruises: {holiday_count}")
    print(f"(iv) Cruises offering > 2 dates: {more_than_2_dates}")
    print(f"(v) Miami and London departure port cruises: {miami_london_count}")


if __name__ == "__main__":
    main(min_steps=35)